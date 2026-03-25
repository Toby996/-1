from __future__ import annotations

import json
import shutil
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from urllib.parse import urlparse

import requests

from app.core.helpers import build_named_output_stem, format_bytes
from app.core.models import AppSettings, DownloadTask
from app.executors.exceptions import DownloadCancelled, DownloadPaused
from app.utils.rate_limit import RateLimiter


class DirectExecutor:
    _PARALLEL_MIN_BYTES = 4 * 1024 * 1024
    _PARALLEL_MAX_WORKERS = 12
    _CHUNK_SIZE = 512 * 1024
    _PROGRESS_INTERVAL = 1.0
    _PART_MAX_RETRIES = 4
    _SINGLE_MAX_RETRIES = 10

    def download(
        self,
        task: DownloadTask,
        settings: AppSettings,
        cancel_event: threading.Event,
        pause_event: threading.Event,
        progress_cb,
    ) -> str:
        url = str(task.selected_format.raw.get("download_url") or task.selected_format.url or "")
        if not url:
            raise RuntimeError("直链下载失败：缺少下载地址。")

        source = str(task.selected_format.raw.get("source") or "").strip().lower()
        output_dir = Path(task.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        ext = self._guess_ext(url) or task.selected_format.ext or "mp4"
        stem = build_named_output_stem(task.task_name or task.video.title, task.selected_format.quality_label)
        target = output_dir / f"{stem}.{ext}"

        existed = target.stat().st_size if target.exists() else 0
        headers = self._default_headers(url, source, task.video.source_url)
        headers.update({str(k): str(v) for k, v in (task.selected_format.raw.get("headers") or {}).items() if k and v})
        total = self._probe_total(url, headers)
        max_workers = self._parallel_worker_count(settings, total, url=url)
        rate_limiter = self._build_rate_limiter(settings)
        if total > 0:
            self._ensure_disk_space(output_dir, max(total - existed, 0))

        if self._should_parallel(total, existed, max_workers, url, headers):
            try:
                return self._download_parallel(
                    url=url,
                    total=total,
                    target=target,
                    headers=headers,
                    max_workers=max_workers,
                    rate_limiter=rate_limiter,
                    cancel_event=cancel_event,
                    pause_event=pause_event,
                    progress_cb=progress_cb,
                )
            except (DownloadCancelled, DownloadPaused):
                raise
            except Exception:
                # Parallel mode is best-effort; fallback to single-stream keeps reliability.
                pass

        return self._download_single_stream(
            url=url,
            target=target,
            headers=headers,
            existed=existed,
            total=total,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            progress_cb=progress_cb,
        )

    def _download_single_stream(
        self,
        *,
        url: str,
        target: Path,
        headers: dict[str, str],
        existed: int,
        total: int,
        rate_limiter: RateLimiter | None,
        cancel_event: threading.Event,
        pause_event: threading.Event,
        progress_cb,
    ) -> str:
        start = time.time()
        downloaded = existed
        base_size = existed
        last_emit_time = time.time()
        retries = 0
        last_error: Exception | None = None

        while True:
            req_headers = dict(headers)
            mode = "wb"
            if existed > 0:
                req_headers["Range"] = f"bytes={existed}-"
                mode = "ab"
            try:
                with requests.get(url, headers=req_headers, stream=True, timeout=30, allow_redirects=True) as resp:
                    if resp.status_code == 416:
                        return self._handle_range_not_satisfiable(
                            url=url,
                            target=target,
                            headers=headers,
                            current_size=existed,
                            cancel_event=cancel_event,
                            pause_event=pause_event,
                            progress_cb=progress_cb,
                            rate_limiter=rate_limiter,
                        )
                    if resp.status_code in (429, 500, 502, 503, 504):
                        raise requests.RequestException(f"HTTP {resp.status_code}")
                    if resp.status_code not in (200, 206):
                        raise RuntimeError(f"直链下载失败：HTTP {resp.status_code}")
                    if resp.status_code == 200 and existed > 0:
                        # Server ignored range: restart full download.
                        existed = 0
                        base_size = 0
                        downloaded = 0
                        mode = "wb"
                    if total <= 0:
                        total = self._response_total(resp, existed)
                        if total > 0:
                            self._ensure_disk_space(target.parent, max(total - existed, 0))
                    progress_cb(
                        {
                            "percent": downloaded / total * 100 if total > 0 else 0.0,
                            "speed_text": "0 B/s",
                            "eta_text": self._eta_text(total, downloaded, 0.0),
                            "downloaded_text": format_bytes(downloaded),
                            "total_text": format_bytes(total) if total > 0 else "-",
                            "status_text": "下载中",
                        }
                    )

                    with target.open(mode) as fh:
                        for chunk in resp.iter_content(chunk_size=self._CHUNK_SIZE):
                            if cancel_event.is_set():
                                raise DownloadCancelled()
                            if pause_event.is_set():
                                raise DownloadPaused()
                            if not chunk:
                                continue
                            if rate_limiter is not None:
                                rate_limiter.acquire(len(chunk))
                            fh.write(chunk)
                            downloaded += len(chunk)
                            elapsed = max(time.time() - start, 0.001)
                            speed = (downloaded - base_size) / elapsed
                            percent = downloaded / total * 100 if total > 0 else 0.0
                            now = time.time()
                            if (now - last_emit_time) >= self._PROGRESS_INTERVAL:
                                progress_cb(
                                    {
                                        "percent": percent,
                                        "speed_text": f"{format_bytes(speed)}/s",
                                        "eta_text": self._eta_text(total, downloaded, speed),
                                        "downloaded_text": format_bytes(downloaded),
                                        "total_text": format_bytes(total) if total > 0 else "-",
                                        "status_text": "下载中",
                                    }
                                )
                                last_emit_time = now
                break
            except (requests.Timeout, requests.RequestException) as exc:
                last_error = exc
                retries += 1
                if retries > self._SINGLE_MAX_RETRIES:
                    break
                time.sleep(min(0.8 * retries, 4.0))
                existed = target.stat().st_size if target.exists() else 0
                downloaded = existed
                continue
            except OSError as exc:
                raise RuntimeError(f"直链下载失败：写入文件失败 {exc}") from exc

        if last_error is not None:
            raise RuntimeError(f"直链下载失败：网络错误 {last_error}") from last_error

        final_size = self._validate_final_size(target, total)
        progress_cb(
            {
                "percent": 100.0,
                "speed_text": "-",
                "eta_text": "00:00",
                "downloaded_text": format_bytes(final_size),
                "total_text": format_bytes(final_size),
                "status_text": "下载完成",
            }
        )
        return str(target)

    def _handle_range_not_satisfiable(
        self,
        *,
        url: str,
        target: Path,
        headers: dict[str, str],
        current_size: int,
        cancel_event: threading.Event,
        pause_event: threading.Event,
        progress_cb,
        rate_limiter: RateLimiter | None = None,
    ) -> str:
        total = self._probe_total(url, headers)
        if target.exists() and total > 0 and current_size == total:
            progress_cb(
                {
                    "percent": 100.0,
                    "speed_text": "-",
                    "eta_text": "00:00",
                    "downloaded_text": format_bytes(current_size),
                    "total_text": format_bytes(current_size),
                    "status_text": "下载完成",
                }
            )
            return str(target)

        if target.exists():
            target.unlink(missing_ok=True)

        return self._download_single_stream(
            url=url,
            target=target,
            headers=headers,
            existed=0,
            total=total,
            rate_limiter=rate_limiter,
            cancel_event=cancel_event,
            pause_event=pause_event,
            progress_cb=progress_cb,
        )

    def _download_parallel(
        self,
        *,
        url: str,
        total: int,
        target: Path,
        headers: dict[str, str],
        max_workers: int,
        rate_limiter: RateLimiter | None,
        cancel_event: threading.Event,
        pause_event: threading.Event,
        progress_cb,
    ) -> str:
        workers = max(2, min(max_workers, self._PARALLEL_MAX_WORKERS))
        ranges = self._split_ranges(total, workers)
        if len(ranges) <= 1:
            return self._download_single_stream(
                url=url,
                target=target,
                headers=headers,
                existed=0,
                total=total,
                rate_limiter=rate_limiter,
                cancel_event=cancel_event,
                pause_event=pause_event,
                progress_cb=progress_cb,
            )

        temp_dir = target.parent / f".{target.stem}_parts"
        temp_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = temp_dir / "manifest.json"
        if not self._part_manifest_matches(manifest_path, url, total, ranges):
            self._cleanup_temp_dir(temp_dir)
            temp_dir.mkdir(parents=True, exist_ok=True)
        self._write_part_manifest(manifest_path, url, total, ranges)
        part_sizes = self._prepare_part_sizes(temp_dir, ranges)
        self._ensure_disk_space(target.parent, max(total - sum(part_sizes.values()), 0))

        lock = threading.Lock()
        stop_event = threading.Event()
        downloaded = sum(part_sizes.values())
        resumed_bytes = downloaded
        started = time.time()
        progress_cb(
            {
                "percent": downloaded / total * 100 if total > 0 else 0.0,
                "speed_text": "0 B/s",
                "eta_text": self._eta_text(total, downloaded, 0.0),
                "downloaded_text": format_bytes(downloaded),
                "total_text": format_bytes(total) if total > 0 else "-",
                "status_text": "下载中(并行)",
            }
        )

        def download_part(index: int, begin: int, end: int) -> None:
            nonlocal downloaded
            part_path = temp_dir / f"{index:03d}.part"
            done_bytes = part_sizes.get(index, 0)
            part_total = end - begin + 1
            if done_bytes >= part_total:
                return
            part_begin = begin + done_bytes
            mode = "ab" if done_bytes > 0 else "wb"
            retries = 0

            while part_begin <= end:
                if stop_event.is_set() or cancel_event.is_set() or pause_event.is_set():
                    return
                part_headers = dict(headers)
                part_headers["Range"] = f"bytes={part_begin}-{end}"
                try:
                    with requests.get(
                        url,
                        headers=part_headers,
                        stream=True,
                        timeout=30,
                        allow_redirects=True,
                    ) as resp:
                        if resp.status_code != 206:
                            raise RuntimeError(f"并行下载不支持分片响应：HTTP {resp.status_code}")
                        with part_path.open(mode) as fh:
                            for chunk in resp.iter_content(chunk_size=self._CHUNK_SIZE):
                                if stop_event.is_set() or cancel_event.is_set() or pause_event.is_set():
                                    return
                                if not chunk:
                                    continue
                                if rate_limiter is not None:
                                    rate_limiter.acquire(len(chunk))
                                fh.write(chunk)
                                part_begin += len(chunk)
                                with lock:
                                    downloaded += len(chunk)
                        mode = "ab"
                        retries = 0
                except (requests.RequestException, OSError):
                    retries += 1
                    if retries > self._PART_MAX_RETRIES:
                        raise
                    time.sleep(min(0.5 * retries, 2.0))

        futures: list[Future] = []
        keep_parts = False
        try:
            with ThreadPoolExecutor(max_workers=len(ranges)) as pool:
                for idx, (begin, end) in enumerate(ranges):
                    futures.append(pool.submit(download_part, idx, begin, end))

                pending = set(futures)
                last_reported = -1
                last_sample_bytes = downloaded
                last_sample_time = time.time()
                smoothed_speed = 0.0
                while pending:
                    if cancel_event.is_set():
                        stop_event.set()
                        raise DownloadCancelled()
                    if pause_event.is_set():
                        stop_event.set()
                        raise DownloadPaused()

                    done, pending = wait(pending, timeout=self._PROGRESS_INTERVAL, return_when=FIRST_COMPLETED)

                    with lock:
                        current = downloaded
                    if current != last_reported:
                        now = time.time()
                        elapsed_sample = max(now - last_sample_time, 0.001)
                        instant_speed = max(current - last_sample_bytes, 0) / elapsed_sample
                        smoothed_speed = instant_speed if smoothed_speed <= 0 else (smoothed_speed * 0.65 + instant_speed * 0.35)
                        progress_cb(
                            {
                                "percent": current / total * 100,
                                "speed_text": f"{format_bytes(smoothed_speed)}/s",
                                "eta_text": self._eta_text(total, current, smoothed_speed),
                                "downloaded_text": format_bytes(current),
                                "total_text": format_bytes(total),
                                "status_text": "下载中(并行)",
                            }
                        )
                        last_sample_bytes = current
                        last_sample_time = now
                        last_reported = current

                    for done_future in done:
                        done_future.result()

                if cancel_event.is_set():
                    raise DownloadCancelled()
                if pause_event.is_set():
                    raise DownloadPaused()

            self._ensure_parts_completed(temp_dir, ranges)
            with target.open("wb") as out:
                for idx in range(len(ranges)):
                    part_path = temp_dir / f"{idx:03d}.part"
                    with part_path.open("rb") as src:
                        shutil.copyfileobj(src, out, length=1024 * 1024)
        except (DownloadCancelled, DownloadPaused):
            keep_parts = True
            raise
        finally:
            if not keep_parts:
                self._cleanup_temp_dir(temp_dir)

        final_size = self._validate_final_size(target, total)
        progress_cb(
            {
                "percent": 100.0,
                "speed_text": "-",
                "eta_text": "00:00",
                "downloaded_text": format_bytes(final_size),
                "total_text": format_bytes(final_size),
                "status_text": "下载完成",
            }
        )
        return str(target)

    def _cleanup_temp_dir(self, path: Path) -> None:
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)

    def _part_manifest_matches(
        self,
        manifest_path: Path,
        url: str,
        total: int,
        ranges: list[tuple[int, int]],
    ) -> bool:
        if not manifest_path.exists():
            return False
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return False
        expected_ranges = [[begin, end] for begin, end in ranges]
        return (
            str(payload.get("url") or "") == url
            and int(payload.get("total") or 0) == total
            and payload.get("ranges") == expected_ranges
        )

    def _write_part_manifest(
        self,
        manifest_path: Path,
        url: str,
        total: int,
        ranges: list[tuple[int, int]],
    ) -> None:
        payload = {
            "url": url,
            "total": int(total),
            "ranges": [[begin, end] for begin, end in ranges],
        }
        manifest_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def _prepare_part_sizes(self, temp_dir: Path, ranges: list[tuple[int, int]]) -> dict[int, int]:
        expected_names = {f"{idx:03d}.part" for idx in range(len(ranges))}
        for part_file in temp_dir.glob("*.part"):
            if part_file.name not in expected_names:
                part_file.unlink(missing_ok=True)

        sizes: dict[int, int] = {}
        for idx, (begin, end) in enumerate(ranges):
            part_path = temp_dir / f"{idx:03d}.part"
            part_size = end - begin + 1
            if not part_path.exists():
                sizes[idx] = 0
                continue
            current = part_path.stat().st_size
            if current > part_size:
                part_path.unlink(missing_ok=True)
                sizes[idx] = 0
                continue
            sizes[idx] = current
        return sizes

    def _ensure_parts_completed(self, temp_dir: Path, ranges: list[tuple[int, int]]) -> None:
        for idx, (begin, end) in enumerate(ranges):
            part_path = temp_dir / f"{idx:03d}.part"
            expected_size = end - begin + 1
            current_size = part_path.stat().st_size if part_path.exists() else 0
            if current_size != expected_size:
                raise RuntimeError("并行分片不完整，稍后重试。")

    def _split_ranges(self, total: int, workers: int) -> list[tuple[int, int]]:
        workers = max(1, workers)
        base = total // workers
        extra = total % workers
        ranges: list[tuple[int, int]] = []
        start = 0
        for i in range(workers):
            size = base + (1 if i < extra else 0)
            if size <= 0:
                continue
            end = start + size - 1
            ranges.append((start, end))
            start = end + 1
        return ranges

    def _should_parallel(
        self,
        total: int,
        existed: int,
        max_workers: int,
        url: str,
        headers: dict[str, str],
    ) -> bool:
        if total < self._PARALLEL_MIN_BYTES:
            return False
        if existed > 0:
            return False
        if max_workers < 2:
            return False
        return self._supports_range(url, headers)

    def _parallel_worker_count(self, settings: AppSettings, total: int, *, url: str = "") -> int:
        configured = max(1, int(settings.max_download_threads or 1))
        max_concurrent = max(1, int(settings.max_concurrent_tasks or 1))
        workers = max(1, configured // max_concurrent)
        workers = min(self._PARALLEL_MAX_WORKERS, workers)
        if total >= 128 * 1024 * 1024:
            workers = min(self._PARALLEL_MAX_WORKERS, max(workers, min(configured, workers + 2)))
        workers = min(workers, self._host_parallel_cap(url))
        return max(1, workers)

    def _host_parallel_cap(self, url: str) -> int:
        host = (urlparse(url).netloc or "").lower()
        if "video.twimg.com" in host or "twimg.com" in host:
            return 2
        if "surrit.com" in host:
            return 3
        return self._PARALLEL_MAX_WORKERS

    def _supports_range(self, url: str, headers: dict[str, str]) -> bool:
        probe_headers = dict(headers)
        probe_headers["Range"] = "bytes=0-1"
        try:
            with requests.get(url, headers=probe_headers, stream=True, timeout=15, allow_redirects=True) as resp:
                if resp.status_code != 206:
                    return False
                return self._response_total(resp, existed=0) > 0
        except Exception:
            return False

    def _response_total(self, resp: requests.Response, existed: int) -> int:
        content_range = str(resp.headers.get("Content-Range") or "")
        # Example: bytes 100-999/1000
        if "/" in content_range:
            total_text = content_range.rsplit("/", 1)[-1].strip()
            if total_text.isdigit():
                return int(total_text)

        content_len = str(resp.headers.get("Content-Length") or "").strip()
        if content_len.isdigit():
            size = int(content_len)
            if resp.status_code == 206:
                return existed + size
            return size
        return 0

    def _probe_total(self, url: str, headers: dict[str, str]) -> int:
        try:
            with requests.head(url, headers=headers, timeout=15, allow_redirects=True) as resp:
                if resp.status_code < 400:
                    return int(resp.headers.get("Content-Length") or 0)
        except Exception:
            pass
        return 0

    def _default_headers(self, url: str, source: str, source_url: str) -> dict[str, str]:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "*/*",
            "Connection": "keep-alive",
        }
        referer = self._choose_referer(url, source, source_url)
        if referer:
            headers["Referer"] = referer
        return headers

    def _choose_referer(self, url: str, source: str, source_url: str) -> str:
        host = (urlparse(url).netloc or "").lower()
        src = (source_url or "").lower()

        if source == "savetwitter":
            return "https://savetwitter.net/"
        if source == "fxtwitter":
            return "https://x.com/"
        if "snapcdn.app" in host or "savetwitter.net" in host:
            return "https://savetwitter.net/"
        if "twimg.com" in host or "x.com" in host or "twitter.com" in host:
            return "https://x.com/"
        if "x.com/" in src or "twitter.com/" in src:
            return "https://x.com/"
        return ""

    def _guess_ext(self, url: str) -> str:
        path = urlparse(url).path
        leaf = path.rsplit("/", 1)[-1]
        if "." in leaf:
            return leaf.rsplit(".", 1)[-1].lower()
        return "mp4"

    def _eta_text(self, total: int, downloaded: int, speed: float) -> str:
        if total <= 0 or speed <= 0:
            return "-"
        remain = max(total - downloaded, 0)
        sec = int(remain / speed)
        mm, ss = divmod(sec, 60)
        return f"{mm:02d}:{ss:02d}"

    def _ensure_disk_space(self, output_dir: Path, required_bytes: int) -> None:
        if required_bytes <= 0:
            return
        try:
            usage = shutil.disk_usage(output_dir)
        except Exception:
            return
        reserve = 64 * 1024 * 1024
        if usage.free < (required_bytes + reserve):
            raise RuntimeError("直链下载失败：磁盘空间不足。")

    def _validate_final_size(self, target: Path, expected_total: int) -> int:
        final_size = target.stat().st_size if target.exists() else 0
        if expected_total > 0 and final_size != expected_total:
            raise RuntimeError(
                f"直链下载失败：文件大小校验不通过（本地 {final_size}，预期 {expected_total}）。"
            )
        return final_size

    def _build_rate_limiter(self, settings: AppSettings) -> RateLimiter | None:
        limit = settings.speed_limit_bytes_per_second()
        if limit <= 0:
            return None
        return RateLimiter(limit)
