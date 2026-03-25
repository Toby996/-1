from __future__ import annotations

import json
from pathlib import Path

from app.core.app_paths import get_data_dir
from app.core.models import AppSettings


class ConfigStore:
    def __init__(self, config_path: Path | None = None) -> None:
        self._config_path = config_path or (get_data_dir() / "settings.json")
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        if config_path is None:
            self._migrate_legacy_file(Path("data/settings.json"))

    def load(self) -> AppSettings:
        if not self._config_path.exists():
            return AppSettings()
        try:
            payload = json.loads(self._config_path.read_text(encoding="utf-8"))
            return AppSettings.from_dict(payload)
        except Exception:
            return AppSettings()

    def save(self, settings: AppSettings) -> None:
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        self._config_path.write_text(
            json.dumps(settings.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _migrate_legacy_file(self, legacy_path: Path) -> None:
        try:
            if self._config_path.exists() or not legacy_path.exists():
                return
            self._config_path.write_text(legacy_path.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:
            return
