# Project Map

## Workspace
- Primary: `F:/codex/video_proj`

## High Risk Modules
- `app/core/task_manager.py`: queue, retries, executor routing, persistence snapshots.
- `app/core/task_scheduler.py`: raw URL ingestion, parser dispatch, DB activation.
- `app/storage/task_database.py`: schema and Telegram activity merge logic.
- `app/gui/pages/tasks_page.py`: progress table and TG records dialog.
- `app/core/shutdown_controller.py`: auto shutdown arm, cancel, and trigger checks.

## Regression Focus
- Adding URL while downloading should not freeze UI.
- Completed tasks should move from active table to completed table.
- Duplicate name and duplicate content checks should still work.
- Telegram refresh should create records and tasks consistently.
