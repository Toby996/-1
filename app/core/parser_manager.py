from __future__ import annotations

from app.core.models import AppSettings, VideoInfo
from app.core.source_registry import SourceRegistry, get_source_registry
from app.parsers.base_parser import BaseParser


class ParserManager:
    def __init__(self, source_registry: SourceRegistry | None = None) -> None:
        self._source_registry = source_registry or get_source_registry()
        self._parsers: list[BaseParser] = self._source_registry.parser_instances()

    def parse(self, url: str, settings: AppSettings) -> VideoInfo:
        items = self.parse_many(url, settings)
        if not items:
            raise RuntimeError("未解析到可下载视频。")
        return items[0]

    def parse_many(self, url: str, settings: AppSettings) -> list[VideoInfo]:
        parser = self.match(url)
        if not parser:
            supported = "、".join(self.supported_platforms())
            raise RuntimeError(f"未匹配到可用解析器，当前支持 {supported}。")
        return parser.parse_many(url, settings)

    def match(self, url: str) -> BaseParser | None:
        for parser in self._parsers:
            if parser.can_handle(url):
                return parser
        return None

    def can_handle_url(self, url: str) -> bool:
        return self.match(url) is not None

    def supported_platforms(self) -> list[str]:
        return self._source_registry.parser_display_names()
