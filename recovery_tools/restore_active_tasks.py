from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.settings_manager import SettingsManager
from app.core.task_manager import TaskManager
from app.storage.history_store import HistoryStore
from app.storage.task_state_store import TaskStateStore


def main() -> int:
    original_schedule = TaskManager._schedule
    TaskManager._schedule = lambda self: None
    try:
        manager = TaskManager(SettingsManager(), HistoryStore(), TaskStateStore())
        manager._persist_active_state()
        tasks = manager.active_tasks()
    finally:
        TaskManager._schedule = original_schedule
    print(f"restored_tasks={len(tasks)}")
    for item in tasks:
        progress = item.get("progress") or {}
        print(
            f"{item.get('task_id')}|{item.get('task_name')}|"
            f"{progress.get('downloaded_text')} / {progress.get('total_text')}|{item.get('status')}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
