from __future__ import annotations

from abc import ABC, abstractmethod

from app.core.models import AppSettings, VideoInfo


class BaseParser(ABC):
    name: str = "base"

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def parse(self, url: str, settings: AppSettings) -> VideoInfo:
        raise NotImplementedError

    def parse_many(self, url: str, settings: AppSettings) -> list[VideoInfo]:
        return [self.parse(url, settings)]
