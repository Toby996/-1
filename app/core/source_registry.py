from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable
from urllib.parse import urlparse

from app.parsers.bilibili_parser import BilibiliParser
from app.parsers.douyin_parser import DouyinParser
from app.parsers.m3u8_parser import M3U8Parser
from app.parsers.missav_parser import MissAVParser
from app.parsers.twitter_parser import TwitterParser

if TYPE_CHECKING:
    from app.core.models import VideoInfo
    from app.parsers.base_parser import BaseParser


@dataclass(frozen=True)
class SourceSpec:
    key: str
    display_name: str
    task_marker: str = ""
    host_keywords: tuple[str, ...] = ()
    url_keywords: tuple[str, ...] = ()
    url_patterns: tuple[re.Pattern[str], ...] = ()
    platform_aliases: tuple[str, ...] = ()
    parser_factory: Callable[[], BaseParser] | None = None

    def matches(self, *, url: str, host: str, platform: str) -> bool:
        platform_value = platform.strip().lower()
        if platform_value:
            aliases = {self.key.lower(), *(x.strip().lower() for x in self.platform_aliases)}
            if platform_value in aliases:
                return True
        if host and any(marker in host for marker in self.host_keywords):
            return True
        if url and any(marker in url for marker in self.url_keywords):
            return True
        if url and any(pattern.search(url) for pattern in self.url_patterns):
            return True
        return False


class SourceRegistry:
    _legacy_markers = (
        "MissAV",
        "MISSAV",
        "Missav",
        "massav",
        "Massav",
        "MASSAV",
        "手动",
        "剪贴板",
    )

    def __init__(self, sources: list[SourceSpec]) -> None:
        self._sources = sources
        labels = {item.task_marker for item in sources if item.task_marker}
        labels.update(self._legacy_markers)
        # Longer labels first to avoid partial prefix stripping.
        self._strip_markers = tuple(sorted(labels, key=len, reverse=True))

    def parser_instances(self) -> list[BaseParser]:
        parsers: list[BaseParser] = []
        for item in self._sources:
            if item.parser_factory is not None:
                parsers.append(item.parser_factory())
        return parsers

    def parser_display_names(self) -> list[str]:
        return [item.display_name for item in self._sources if item.parser_factory is not None]

    def identify(self, *, url: str = "", platform: str = "") -> SourceSpec | None:
        url_value = str(url or "").strip().lower()
        host = urlparse(url_value).netloc.lower()
        platform_value = str(platform or "").strip().lower()
        if platform_value:
            for item in self._sources:
                if item.matches(url="", host="", platform=platform_value):
                    return item
        if host:
            for item in self._sources:
                if item.matches(url="", host=host, platform=""):
                    return item
        for item in self._sources:
            if item.matches(url=url_value, host="", platform=""):
                return item
        return None

    def marker_for(self, video: VideoInfo | None = None, *, source_url: str = "") -> str:
        platform = str(getattr(video, "platform", "") or "")
        url = str(source_url or getattr(video, "source_url", "") or "")
        matched = self.identify(url=url, platform=platform)
        return matched.task_marker if matched else ""

    def strip_marker(self, text: str) -> str:
        value = str(text or "").strip()
        for label in self._strip_markers:
            prefix = f"【{label}】"
            if value.startswith(prefix):
                return value[len(prefix) :].strip()
        return value


def build_default_source_registry() -> SourceRegistry:
    return SourceRegistry(
        [
            SourceSpec(
                key="twitter",
                display_name="Twitter/X",
                task_marker="X",
                host_keywords=("x.com", "twitter.com"),
                url_keywords=("x.com/", "twitter.com/", "mobile.twitter.com/"),
                parser_factory=TwitterParser,
            ),
            SourceSpec(
                key="bilibili",
                display_name="Bilibili",
                host_keywords=("bilibili.com", "b23.tv"),
                url_keywords=("bilibili.com/video/", "b23.tv/"),
                parser_factory=BilibiliParser,
            ),
            SourceSpec(
                key="douyin",
                display_name="Douyin",
                host_keywords=("douyin.com", "iesdouyin.com"),
                url_keywords=("douyin.com/", "iesdouyin.com/"),
                parser_factory=DouyinParser,
            ),
            SourceSpec(
                key="missav",
                display_name="MissAV",
                task_marker="massav",
                host_keywords=("missav.",),
                url_keywords=("missav.",),
                parser_factory=MissAVParser,
            ),
            SourceSpec(
                key="m3u8",
                display_name="M3U8",
                url_patterns=(re.compile(r"^https?://.+\.m3u8(?:\?.*)?$", re.IGNORECASE),),
                parser_factory=M3U8Parser,
            ),
            SourceSpec(
                key="telegram",
                display_name="Telegram Link",
                task_marker="TG",
                host_keywords=("t.me", "telegram.me", "telegram.org"),
                url_keywords=("t.me/", "telegram.me/", "telegram.org/"),
            ),
        ]
    )


_DEFAULT_SOURCE_REGISTRY = build_default_source_registry()


def get_source_registry() -> SourceRegistry:
    return _DEFAULT_SOURCE_REGISTRY
