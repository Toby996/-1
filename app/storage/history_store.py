from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.core.app_paths import get_data_dir
from app.core.models import DownloadTask


class HistoryStore:
    RETENTION_DAYS = 7
    MAX_ITEMS = 2000

    def __init__(self, history_path: Path | None = None) -> None:
        self._history_path = history_path or (get_data_dir() / "history.json")
        self._history_path.parent.mkdir(parents=True, exist_ok=True)
        if history_path is None:
            self._migrate_legacy_file(Path("data/history.json"))

    def load(self) -> list[dict[str, Any]]:
        if not self._history_path.exists():
            return []
        try:
            payload = json.loads(self._history_path.read_text(encoding="utf-8"))
            if not isinstance(payload, list):
                return []
            cleaned = self._prune(payload)
            if len(cleaned) != len(payload):
                self._write(cleaned)
            return cleaned
        except Exception:
            return []

    def append_task(self, task: DownloadTask) -> None:
        history = self.load()
        history.insert(0, task.to_dict())
        self._write(self._prune(history))

    def _prune(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cutoff = datetime.now() - timedelta(days=self.RETENTION_DAYS)
        kept: list[dict[str, Any]] = []
        for item in items:
            ts = self._parse_item_time(item)
            if ts and ts >= cutoff:
                kept.append(item)
        return kept[: self.MAX_ITEMS]

    def _parse_item_time(self, item: dict[str, Any]) -> datetime | None:
        for key in ("completed_at", "created_at"):
            value = str(item.get(key) or "").strip()
            if not value:
                continue
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if parsed.tzinfo is not None:
                    parsed = parsed.astimezone().replace(tzinfo=None)
                return parsed
            except Exception:
                continue
        return None

    def _write(self, items: list[dict[str, Any]]) -> None:
        self._history_path.write_text(
            json.dumps(items, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _migrate_legacy_file(self, legacy_path: Path) -> None:
        try:
            if self._history_path.exists() or not legacy_path.exists():
                return
            self._history_path.write_text(legacy_path.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:
            return
