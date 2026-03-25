from __future__ import annotations

import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.request import Request, urlopen

import requests
from requests.adapters import HTTPAdapter

from app.core.helpers import build_output_stem, format_bytes
from app.core.models import AppSettings, DownloadTask
from app.executors.exceptions import DownloadCancelled, DownloadPaused
from app.executors.m3u8_utils import fetch_text, parse_master_playlist, parse_media_playlist
from app.utils.ffmpeg import ensure_ffmpeg_in_path_for_process, ffmpeg_executable, is_ffmpeg_available
from app.utils.rate_limit import RateLimiter

try:
    from Cryptodome.Cipher import AES
except Exception:  # pragma: no cover
    try:
        from Crypto.Cipher import AES  # type: ignore
    except Exception:  # pragma: no cover
        AES = None


class M3U8Executor:
    _NETWORK_RETRIES = 5
    _PROGRESS_INTERVAL = 1.0
    _SEGMENT_CHUNK_SIZE = 256 * 1024
    _MAX_SEGMENT_WORKERS = 16

    def download(
        self,
        task: DownloadTask,
        settings: AppSettings,
        cancel_event: threading.Event,
        pause_event: threading.Event,
        progress_cb,
    ) -> str:
        output_dir = Path(task.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        stem = build_output_stem(task.video, task.selected_format.quality_label)
        temp_dir = output_dir / f".{stem}_parts"
        temp_dir.mkdir(parents=True, exist_ok=True)

        playlist_url = task.selected_format.url or task.video.source_url
        headers = self._request_headers(task)
        media = self._resolve_media_playlist(playlist_url, headers)
        total_segments = len(media.segment_urls)
        max_workers = self._segment_worker_count(task, settings, total_segments)
        session_factory, close_sessions = self._thread_local_session_factory(max_workers)
        key_data = (
            self._load_key(media.key_info.uri, headers, session_factory)
            if media.key_info and media.key_info.method == "AES-128"
            else None
        )
        if media.key_info and media.key_info.method == "AES-128" and AES is None:
            raise RuntimeError("缺少 AES 解密依赖，请安装 pycryptodome。")

        if total_segments == 0:
            raise RuntimeError("M3U8 未解析到 TS 分片。")
        rate_limiter = self._build_rate_limiter(settings)

        if self._has_full_segment_set(temp_dir, total_segments):
            output_path = output_dir / f"{stem}.mp4"
            self._merge_segments(temp_dir, output_path)
            progress_cb(
                {
                    "percent": 100.0,
                    "speed_text": "-",
                    "eta_text": "00:00",
                    "downloaded_text": format_bytes(output_path.stat().st_size),
                    "total_text": format_bytes(output_path.stat().st_size),
                    "status_text": "合并完成",
                }
            )
            return str(output_path)

        stats = _SegmentStats(total=total_segments)
        last_progress_emit = 0.0

        try:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futures: list[Future] = []
                for idx, seg_url in enumerate(media.segment_urls):
                    seg_path = temp_dir / f"{idx:06d}.ts"
                    futures.append(
                        pool.submit(
                            self._download_one_segment,
                            idx,
                            seg_url,
                            seg_path,
                            key_data,
                            media.key_info.iv_hex if media.key_info else "",
                            media.media_sequence,
                            headers,
                            rate_limiter,
                            cancel_event,
                            pause_event,
                            session_factory,
                        )
                    )

                for done in as_completed(futures):
                    if cancel_event.is_set():
                        raise DownloadCancelled()
                    if pause_event.is_set():
                        raise DownloadPaused()
                    size = int(done.result())
                    stats.done += 1
                    stats.downloaded_bytes += size
                    elapsed = max(time.time() - stats.start_ts, 0.001)
                    speed = stats.downloaded_bytes / elapsed
                    now = time.time()
                    if stats.done >= stats.total or (now - last_progress_emit) >= self._PROGRESS_INTERVAL:
                        progress_cb(
                            {
                                "percent": stats.done / stats.total * 100,
                                "speed_text": f"{format_bytes(speed)}/s",
                                "eta_text": self._eta_text(
                                    remaining_segments=stats.total - stats.done,
                                    speed_bytes=speed,
                                    downloaded_bytes=stats.downloaded_bytes,
                                    done_segments=stats.done,
                                ),
                                "downloaded_text": f"{stats.done}/{stats.total} 分片",
                                "total_text": str(stats.total),
                                "status_text": f"下载中({max_workers}线程)",
                            }
                        )
                        last_progress_emit = now
        finally:
            close_sessions()

        if cancel_event.is_set():
            raise DownloadCancelled()
        if pause_event.is_set():
            raise DownloadPaused()

        output_path = output_dir / f"{stem}.mp4"
        self._ensure_merge_space(temp_dir, output_dir)
        self._merge_segments(temp_dir, output_path)
        if output_path.stat().st_size <= 0:
            raise RuntimeError("M3U8 合并失败：输出文件为空。")
        progress_cb(
            {
                "percent": 100.0,
                "speed_text": "-",
                "eta_text": "-",
                "downloaded_text": format_bytes(output_path.stat().st_size),
                "total_text": format_bytes(output_path.stat().st_size),
                "status_text": "合并完成",
            }
        )
        return str(output_path)

    def _resolve_media_playlist(self, playlist_url: str, headers: dict[str, str]):
        content = fetch_text(playlist_url, headers=headers)
        if "#EXT-X-STREAM-INF" in content:
            variants = parse_master_playlist(playlist_url, content)
            if not variants:
                raise RuntimeError("主 M3U8 解析失败，未找到子清晰度。")
            return parse_media_playlist(variants[0].playlist_url, fetch_text(variants[0].playlist_url, headers=headers))
        return parse_media_playlist(playlist_url, content)

    def _download_one_segment(
        self,
        idx: int,
        segment_url: str,
        segment_path: Path,
        key_data: bytes | None,
        iv_hex: str,
        media_sequence: int,
        headers: dict[str, str],
        rate_limiter: RateLimiter | None,
        cancel_event: threading.Event,
        pause_event: threading.Event,
        session_factory: Callable[[], requests.Session],
    ) -> int:
        if cancel_event.is_set():
            raise DownloadCancelled()
        if pause_event.is_set():
            raise DownloadPaused()
        if segment_path.exists() and segment_path.stat().st_size > 0:
            return int(segment_path.stat().st_size)

        content = self._fetch_bytes_retry(
            segment_url,
            retries=3,
            headers=headers,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            session_factory=session_factory,
        )
        if key_data:
            iv = self._build_iv(iv_hex, media_sequence + idx)
            cipher = AES.new(key_data, AES.MODE_CBC, iv=iv)
            content = cipher.decrypt(content)
        segment_path.write_bytes(content)
        return len(content)

    def _fetch_bytes_retry(
        self,
        url: str,
        retries: int,
        headers: dict[str, str],
        rate_limiter: RateLimiter | None,
        cancel_event: threading.Event,
        pause_event: threading.Event,
        session_factory: Callable[[], requests.Session],
    ) -> bytes:
        last_exc: Exception | None = None
        attempts = max(retries, self._NETWORK_RETRIES)
        for idx in range(attempts):
            if cancel_event.is_set():
                raise DownloadCancelled()
            if pause_event.is_set():
                raise DownloadPaused()
            try:
                session = session_factory()
                with session.get(url, headers=headers, timeout=20, stream=True) as resp:
                    resp.raise_for_status()
                    chunks: list[bytes] = []
                    for chunk in resp.iter_content(chunk_size=self._SEGMENT_CHUNK_SIZE):
                        if cancel_event.is_set():
                            raise DownloadCancelled()
                        if pause_event.is_set():
                            raise DownloadPaused()
                        if not chunk:
                            continue
                        if rate_limiter is not None:
                            rate_limiter.acquire(len(chunk))
                        chunks.append(chunk)
                    return b"".join(chunks)
            except Exception as exc:
                last_exc = exc
            try:
                req = Request(url, headers=headers)
                with urlopen(req, timeout=20) as resp:
                    chunks: list[bytes] = []
                    while True:
                        if cancel_event.is_set():
                            raise DownloadCancelled()
                        if pause_event.is_set():
                            raise DownloadPaused()
                        chunk = resp.read(self._SEGMENT_CHUNK_SIZE)
                        if not chunk:
                            break
                        if rate_limiter is not None:
                            rate_limiter.acquire(len(chunk))
                        chunks.append(chunk)
                    return b"".join(chunks)
            except Exception as exc:
                last_exc = exc
                time.sleep(min(0.5 * (idx + 1), 2.0))
        raise RuntimeError(f"分片下载失败: {last_exc}")

    def _load_key(
        self,
        key_url: str,
        headers: dict[str, str],
        session_factory: Callable[[], requests.Session],
    ) -> bytes:
        last_exc: Exception | None = None
        for idx in range(self._NETWORK_RETRIES):
            try:
                session = session_factory()
                resp = session.get(key_url, headers=headers, timeout=20)
                resp.raise_for_status()
                return resp.content
            except Exception as exc:
                last_exc = exc
            try:
                req = Request(key_url, headers=headers)
                with urlopen(req, timeout=20) as resp:
                    return resp.read()
            except Exception as exc:
                last_exc = exc
                time.sleep(min(0.5 * (idx + 1), 2.0))
        raise RuntimeError(f"密钥下载失败: {last_exc}")

    def _request_headers(self, task: DownloadTask) -> dict[str, str]:
        raw_headers = task.selected_format.raw.get("headers") or {}
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        }
        for key, value in raw_headers.items():
            if key and value:
                headers[str(key)] = str(value)
        return headers

    def _build_iv(self, iv_hex: str, seq_num: int) -> bytes:
        if iv_hex:
            raw = iv_hex.lower().replace("0x", "")
            iv = bytes.fromhex(raw)
            return iv.rjust(16, b"\x00")[:16]
        return int(seq_num).to_bytes(16, "big")

    def _merge_segments(self, temp_dir: Path, output_path: Path) -> None:
        segments = sorted(temp_dir.glob("*.ts"))
        if not segments:
            raise RuntimeError("没有可合并的分片文件。")

        ensure_ffmpeg_in_path_for_process()
        if is_ffmpeg_available():
            list_file = temp_dir / "concat.txt"
            list_file.write_text(
                "\n".join(f"file '{seg.name}'" for seg in segments),
                encoding="utf-8",
            )
            cmd = [
                ffmpeg_executable(),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c",
                "copy",
                str(output_path),
            ]
            try:
                result = subprocess.run(cmd, cwd=str(temp_dir), capture_output=True, text=True)
            except FileNotFoundError:
                result = None
            if result and result.returncode == 0 and output_path.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
                return

        # fallback: simple binary merge
        ts_output = output_path.with_suffix(".ts")
        ts_output.unlink(missing_ok=True)
        output_path.unlink(missing_ok=True)
        with ts_output.open("wb") as writer:
            for seg in segments:
                writer.write(seg.read_bytes())
        shutil.move(str(ts_output), str(output_path))
        shutil.rmtree(temp_dir, ignore_errors=True)

    def _ensure_merge_space(self, temp_dir: Path, output_dir: Path) -> None:
        try:
            required = sum(path.stat().st_size for path in temp_dir.glob("*.ts"))
            free = shutil.disk_usage(output_dir).free
        except Exception:
            return
        reserve = 64 * 1024 * 1024
        if required > 0 and free < (required + reserve):
            raise RuntimeError("M3U8 合并失败：磁盘空间不足。")

    def _build_rate_limiter(self, settings: AppSettings) -> RateLimiter | None:
        limit = settings.speed_limit_bytes_per_second()
        if limit <= 0:
            return None
        return RateLimiter(limit)

    def _has_full_segment_set(self, temp_dir: Path, total_segments: int) -> bool:
        if total_segments <= 0 or not temp_dir.exists():
            return False
        return len(list(temp_dir.glob("*.ts"))) >= total_segments

    def _segment_worker_count(
        self,
        task: DownloadTask,
        settings: AppSettings,
        total_segments: int,
    ) -> int:
        if total_segments <= 1:
            return 1
        configured = max(1, int(settings.max_download_threads or 1))
        workers = configured
        source = str(task.selected_format.raw.get("source") or task.video.platform or "").strip().lower()
        if total_segments >= 600:
            workers = max(workers, configured + 4)
        if source == "missav":
            workers = max(workers, configured * 2)
        return min(total_segments, self._MAX_SEGMENT_WORKERS, max(2, workers))

    def _thread_local_session_factory(
        self,
        pool_size: int,
    ) -> tuple[Callable[[], requests.Session], Callable[[], None]]:
        local = threading.local()
        sessions: list[requests.Session] = []
        sessions_lock = threading.Lock()

        def session_factory() -> requests.Session:
            session = getattr(local, "session", None)
            if session is None:
                session = requests.Session()
                adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size, max_retries=0, pool_block=False)
                session.mount("http://", adapter)
                session.mount("https://", adapter)
                local.session = session
                with sessions_lock:
                    sessions.append(session)
            return session

        def close_sessions() -> None:
            with sessions_lock:
                existing = list(sessions)
                sessions.clear()
            for session in existing:
                try:
                    session.close()
                except Exception:
                    continue

        return session_factory, close_sessions

    def _eta_text(
        self,
        remaining_segments: int,
        speed_bytes: float,
        downloaded_bytes: int,
        done_segments: int,
    ) -> str:
        if remaining_segments <= 0:
            return "00:00"
        if speed_bytes <= 0:
            return "-"
        # estimate remaining by average segment size
        per_seg = max(downloaded_bytes / max(1, done_segments), 1)
        sec = int((remaining_segments * per_seg) / speed_bytes)
        mm, ss = divmod(sec, 60)
        return f"{mm:02d}:{ss:02d}"


class _SegmentStats:
    def __init__(self, total: int) -> None:
        self.total = total
        self.done = 0
        self.downloaded_bytes = 0
        self.start_ts = time.time()
