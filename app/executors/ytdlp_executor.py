from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Callable

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from app.core.helpers import build_named_output_stem, format_bytes
from app.core.models import AppSettings, DownloadTask
from app.executors.exceptions import DownloadCancelled, DownloadPaused


class YtDlpExecutor:
    def download(
        self,
        task: DownloadTask,
        settings: AppSettings,
        cancel_event: threading.Event,
        pause_event: threading.Event,
        progress_cb: Callable[[dict], None],
    ) -> str:
        output_dir = Path(task.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        stem = build_named_output_stem(task.task_name or task.video.title, task.selected_format.quality_label)
        outtmpl = str(output_dir / f"{stem}.%(ext)s")
        selected = task.selected_format

        fmt = selected.format_id
        if selected.has_audio:
            format_selector = f"{fmt}/{fmt}+bestaudio/best"
        else:
            format_selector = f"{fmt}+bestaudio/{fmt}/best"

        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "format": format_selector,
            "outtmpl": outtmpl,
            "continuedl": True,
            "retries": max(1, settings.retry_times),
            "concurrent_fragment_downloads": max(1, settings.max_download_threads),
            "progress_hooks": [self._hook(progress_cb, cancel_event, pause_event)],
            "merge_output_format": "mp4" if settings.auto_merge_av else None,
        }
        rate_limit = settings.speed_limit_bytes_per_second()
        if rate_limit > 0:
            opts["ratelimit"] = rate_limit
        if settings.cookies_browser:
            opts["cookiesfrombrowser"] = (settings.cookies_browser,)

        try:
            info = self._extract_download(task.video.source_url, opts)
            path = self._resolve_output_path(output_dir, stem, info)
            return str(path)
        except DownloadError as exc:
            if settings.cookies_browser and self._is_cookie_error(exc):
                fallback = dict(opts)
                fallback.pop("cookiesfrombrowser", None)
                try:
                    info = self._extract_download(task.video.source_url, fallback)
                    path = self._resolve_output_path(output_dir, stem, info)
                    return str(path)
                except DownloadError as retry_exc:
                    raise RuntimeError(self._map_error(retry_exc)) from retry_exc
            reason = str(exc).lower()
            if "cancelled by user" in reason:
                if pause_event.is_set():
                    raise DownloadPaused from exc
                raise DownloadCancelled from exc
            raise RuntimeError(self._map_error(exc)) from exc

    def _hook(
        self,
        progress_cb: Callable[[dict], None],
        cancel_event: threading.Event,
        pause_event: threading.Event,
    ) -> Callable[[dict], None]:
        last_emit_time = 0.0

        def inner(data: dict) -> None:
            nonlocal last_emit_time
            if cancel_event.is_set():
                raise DownloadError("cancelled by user")
            if pause_event.is_set():
                raise DownloadError("cancelled by user")
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            downloaded = data.get("downloaded_bytes") or 0
            percent = (downloaded / total * 100) if total else 0.0
            if percent <= 0.0:
                percent = self._parse_percent_text(data.get("_percent_str"))
            status = str(data.get("status") or "")
            if status == "finished":
                percent = 100.0
            payload = {
                "percent": max(0.0, min(100.0, percent)),
                "speed_text": self._speed_text(data.get("speed")),
                "eta_text": self._eta_text(data.get("eta")),
                "downloaded_text": format_bytes(downloaded),
                "total_text": format_bytes(total) if total else "-",
                "status_text": "下载完成，处理中" if status == "finished" else "下载中",
            }
            now = time.monotonic()
            if status == "finished" or (now - last_emit_time) >= 1.0:
                progress_cb(payload)
                last_emit_time = now

        return inner

    def _parse_percent_text(self, value: object) -> float:
        text = str(value or "").strip()
        if not text:
            return 0.0
        matched = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
        if not matched:
            return 0.0
        try:
            return max(0.0, min(100.0, float(matched.group(1))))
        except ValueError:
            return 0.0

    def _speed_text(self, speed: float | int | None) -> str:
        if not speed:
            return "0 B/s"
        return f"{format_bytes(speed)}/s"

    def _eta_text(self, eta: int | None) -> str:
        if not eta:
            return "-"
        mm, ss = divmod(int(eta), 60)
        return f"{mm:02d}:{ss:02d}"

    def _resolve_output_path(self, output_dir: Path, stem: str, info: dict) -> Path:
        # yt-dlp may change extension after merge; use glob fallback.
        ext = str(info.get("ext") or "mp4")
        candidate = output_dir / f"{stem}.{ext}"
        if candidate.exists():
            return candidate
        matches = sorted(output_dir.glob(f"{stem}.*"), key=lambda p: p.stat().st_mtime, reverse=True)
        if matches:
            return matches[0]
        return candidate

    def _map_error(self, exc: Exception) -> str:
        text = str(exc).lower()
        if "private" in text or "protected" in text or "login required" in text:
            return "帖子私密或受限，无法下载。"
        if "cookie" in text:
            return "浏览器 Cookie 读取失败，请关闭浏览器后重试或关闭 Cookie。"
        if "no video" in text:
            return "链接中没有可下载视频。"
        if "deleted" in text or "not found" in text:
            return "视频已删除或不存在。"
        if "429" in text or "too many requests" in text:
            return "请求过于频繁，请稍后重试。"
        if "network" in text or "timed out" in text or "connection" in text:
            return "网络错误，已终止下载。"
        return f"下载失败: {exc}"

    def _extract_download(self, url: str, opts: dict) -> dict:
        with YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=True)

    def _is_cookie_error(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return "cookie" in text and ("failed to load cookies" in text or "could not copy" in text)
