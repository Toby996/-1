from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.core.app_paths import get_data_dir


class TaskStateStore:
    def __init__(self, state_path: Path | None = None) -> None:
        self._state_path = state_path or (get_data_dir() / "active_tasks.json")
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        if state_path is None:
            self._migrate_legacy_file(Path("data/active_tasks.json"))

    def load(self) -> dict[str, Any]:
        if not self._state_path.exists():
            return {"tasks": [], "queue": [], "running": []}
        try:
            payload = json.loads(self._state_path.read_text(encoding="utf-8"))
        except Exception:
            return {"tasks": [], "queue": [], "running": []}
        if not isinstance(payload, dict):
            return {"tasks": [], "queue": [], "running": []}
        tasks = payload.get("tasks")
        queue = payload.get("queue")
        running = payload.get("running")
        return {
            "tasks": tasks if isinstance(tasks, list) else [],
            "queue": queue if isinstance(queue, list) else [],
            "running": running if isinstance(running, list) else [],
        }

    def save(self, payload: dict[str, Any]) -> None:
        normalized = {
            "tasks": list(payload.get("tasks") or []),
            "queue": list(payload.get("queue") or []),
            "running": list(payload.get("running") or []),
        }
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(
            json.dumps(normalized, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _migrate_legacy_file(self, legacy_path: Path) -> None:
        try:
            if self._state_path.exists() or not legacy_path.exists():
                return
            self._state_path.write_text(legacy_path.read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:
            return
