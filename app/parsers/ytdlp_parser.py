from __future__ import annotations

from typing import Any

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from app.core.models import AppSettings, VideoFormat, VideoInfo
from app.parsers.base_parser import BaseParser


class YtDlpParser(BaseParser):
    domain_keywords: tuple[str, ...] = ()
    name = "ytdlp"

    def can_handle(self, url: str) -> bool:
        lower = url.lower().strip()
        return any(k in lower for k in self.domain_keywords)

    def parse(self, url: str, settings: AppSettings) -> VideoInfo:
        items = self.parse_many(url, settings)
        if not items:
            raise RuntimeError("未识别到可下载视频，可能为私密内容或链接无效。")
        return items[0]

    def parse_many(self, url: str, settings: AppSettings) -> list[VideoInfo]:
        opts = self._build_opts(settings.cookies_browser)
        try:
            info = self._extract_once(url, opts)
        except DownloadError as exc:
            if settings.cookies_browser and self._is_cookie_error(exc):
                fallback_opts = self._build_opts(None)
                try:
                    info = self._extract_once(url, fallback_opts)
                except DownloadError as retry_exc:
                    raise RuntimeError(self._map_error(retry_exc)) from retry_exc
            else:
                raise RuntimeError(self._map_error(exc)) from exc

        return self._build_video_infos(info, url)

    def _first_entry(self, info: dict[str, Any]) -> dict[str, Any]:
        entries = info.get("entries")
        if isinstance(entries, list):
            for item in entries:
                if item:
                    return item
        return info

    def _build_video_infos(self, info: dict[str, Any], url: str) -> list[VideoInfo]:
        entries = info.get("entries")
        items = [item for item in entries if isinstance(item, dict)] if isinstance(entries, list) else [info]
        output: list[VideoInfo] = []
        total = len(items)
        for index, item in enumerate(items, start=1):
            formats = self._extract_formats(item.get("formats") or [])
            if not formats:
                continue
            title = str(item.get("title") or info.get("title") or "unknown")
            if total > 1:
                title = f"{title} ({index}/{total})"
            output.append(
                VideoInfo(
                    platform=self.name,
                    source_url=str(item.get("webpage_url") or url),
                    video_id=str(item.get("id") or info.get("id") or f"unknown-{index}"),
                    title=title,
                    uploader=str(item.get("uploader") or item.get("channel") or info.get("uploader") or info.get("channel") or "unknown"),
                    duration=float(item.get("duration") or 0.0),
                    thumbnail=str(item.get("thumbnail") or info.get("thumbnail") or ""),
                    formats=formats,
                    extra={"entry_index": index, "entry_count": total},
                )
            )
        if not output:
            raise RuntimeError("未识别到可下载视频，可能为私密内容或链接无效。")
        return output

    def _extract_formats(self, raw: list[dict[str, Any]]) -> list[VideoFormat]:
        output: list[VideoFormat] = []
        seen: set[tuple[str, str, int]] = set()
        for fmt in raw:
            fmt_id = str(fmt.get("format_id") or "")
            vcodec = str(fmt.get("vcodec") or "none")
            ext = str(fmt.get("ext") or "")
            if not fmt_id or vcodec == "none":
                continue
            height = int(fmt.get("height") or 0)
            fps = int(fmt.get("fps") or 0)
            quality = f"{height}p" if height else str(fmt.get("format_note") or fmt_id)
            key = (fmt_id, quality, fps)
            if key in seen:
                continue
            seen.add(key)
            has_audio = str(fmt.get("acodec") or "none") != "none"
            output.append(
                VideoFormat(
                    format_id=fmt_id,
                    quality_label=quality,
                    ext=ext or "mp4",
                    has_audio=has_audio,
                    width=int(fmt.get("width") or 0),
                    height=height,
                    fps=fps,
                    protocol=str(fmt.get("protocol") or ""),
                    url=str(fmt.get("url") or ""),
                    note=str(fmt.get("format_note") or ""),
                    raw=fmt,
                )
            )
        output.sort(key=lambda x: (x.height, x.fps, x.has_audio), reverse=True)
        return output

    def _map_error(self, exc: Exception) -> str:
        message = str(exc).lower()
        if "cookie" in message:
            return "浏览器 Cookie 读取失败，请关闭浏览器后重试，或在设置中关闭 Cookie。"
        if "private" in message or "login required" in message or "protected" in message:
            return "帖子私密或需要登录，无法下载。"
        if "no video" in message:
            return "链接中未找到视频。"
        if "deleted" in message or "not found" in message:
            return "视频不存在或已被删除。"
        if "network" in message or "timed out" in message:
            return "网络异常，请稍后重试。"
        return f"解析失败: {exc}"

    def _build_opts(self, cookies_browser: str | None) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
        }
        if cookies_browser:
            opts["cookiesfrombrowser"] = (cookies_browser,)
        return opts

    def _extract_once(self, url: str, opts: dict[str, Any]) -> dict:
        with YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)

    def _is_cookie_error(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return "cookie" in text and ("could not copy" in text or "failed to load cookies" in text)
