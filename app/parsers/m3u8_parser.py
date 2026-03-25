from __future__ import annotations

import re
from urllib.parse import urlparse

from app.core.models import AppSettings, VideoFormat, VideoInfo
from app.executors.m3u8_utils import fetch_text, parse_master_playlist, parse_media_playlist
from app.parsers.base_parser import BaseParser


class M3U8Parser(BaseParser):
    name = "m3u8"
    _link_re = re.compile(r"^https?://.+\.m3u8(?:\?.*)?$", re.IGNORECASE)

    def can_handle(self, url: str) -> bool:
        return bool(self._link_re.search(url.strip()))

    def parse(self, url: str, settings: AppSettings) -> VideoInfo:
        content = fetch_text(url)
        formats: list[VideoFormat] = []
        if "#EXT-X-STREAM-INF" in content:
            variants = parse_master_playlist(url, content)
            if not variants:
                raise RuntimeError("M3U8 主播放列表解析失败，未找到清晰度。")
            for idx, item in enumerate(variants, start=1):
                formats.append(
                    VideoFormat(
                        format_id=f"m3u8-{idx}",
                        quality_label=item.quality_label,
                        ext="mp4",
                        has_audio=True,
                        url=item.playlist_url,
                        protocol="m3u8",
                    )
                )
            duration = 0.0
        else:
            media = parse_media_playlist(url, content)
            formats.append(
                VideoFormat(
                    format_id="m3u8-single",
                    quality_label="原始",
                    ext="mp4",
                    has_audio=True,
                    url=url,
                    protocol="m3u8",
                    note="AES-128" if media.key_info else "",
                )
            )
            duration = media.duration

        video_id = self._guess_id(url)
        return VideoInfo(
            platform=self.name,
            source_url=url,
            video_id=video_id,
            title=f"M3U8_{video_id}",
            uploader="m3u8",
            duration=duration,
            thumbnail="",
            formats=formats,
            extra={"is_m3u8": True},
        )

    def _guess_id(self, url: str) -> str:
        path = urlparse(url).path
        leaf = path.rsplit("/", 1)[-1]
        if leaf.endswith(".m3u8"):
            return leaf[:-5] or "stream"
        return leaf or "stream"