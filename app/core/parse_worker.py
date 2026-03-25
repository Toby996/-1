from __future__ import annotations

from PySide6.QtCore import QObject, Signal, Slot

from app.core.parser_manager import ParserManager
from app.core.settings_manager import SettingsManager


class ParseWorker(QObject):
    finished = Signal()
    item_ok = Signal(dict)
    item_error = Signal(str, str)
    log = Signal(str)

    def __init__(
        self,
        parser_manager: ParserManager,
        settings_manager: SettingsManager,
        urls: list[str],
    ) -> None:
        super().__init__()
        self._parser_manager = parser_manager
        self._settings_manager = settings_manager
        self._urls = urls

    @Slot()
    def run(self) -> None:
        settings = self._settings_manager.settings
        for url in self._urls:
            try:
                self.log.emit(f"解析: {url}")
                infos = self._parser_manager.parse_many(url, settings)
                for info in infos:
                    self.item_ok.emit(info.to_dict())
            except Exception as exc:
                self.item_error.emit(url, str(exc))
        self.finished.emit()
