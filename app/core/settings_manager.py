from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from app.core.models import AppSettings
from app.storage.config_store import ConfigStore


class SettingsManager(QObject):
    changed = Signal(dict)

    def __init__(self, store: ConfigStore | None = None) -> None:
        super().__init__()
        self._store = store or ConfigStore()
        self._settings = self._store.load()

    @property
    def settings(self) -> AppSettings:
        return self._settings

    def update(self, settings: AppSettings) -> None:
        self._settings = settings
        self._store.save(settings)
        self.changed.emit(settings.to_dict())