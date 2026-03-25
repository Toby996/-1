---
name: video-downloader-maintenance
description: Maintain and upgrade the desktop video downloader project in F:/codex/video_proj. Use this skill for parser and source extension, task scheduler and persistence changes, Telegram intake troubleshooting, GUI regression fixes, pytest verification, and PyInstaller release packaging for video_downloader.exe.
---

# Video Downloader Maintenance

## Quick Workflow
1. Work in `F:/codex/video_proj`.
2. Reproduce with logs and database state before code edits.
3. Implement minimal safe changes and keep task data compatible.
4. Run `python -m pytest -q`.
5. Build and overwrite executable with `build_exe.ps1`.
6. If process is running, close then relaunch latest `video_downloader.exe`.

## Core Rules
- Keep existing behavior unless request explicitly changes it.
- Keep task persistence intact: do not break `tasks.db` compatibility.
- Keep heavy work off the UI thread.
- Update `app/core/source_registry.py` first for source matching and labels.
- Update parser code and tests in the same change.
- Validate duplicate checks for both active and completed tasks.

## Project Entry Points
- App start: `app/main.py`
- Main window wiring: `app/gui/main_window.py`
- Task scheduling: `app/core/task_scheduler.py`
- Runtime task execution: `app/core/task_manager.py`
- Parser selection: `app/core/parser_manager.py`
- Source registry: `app/core/source_registry.py`
- Telegram polling: `app/core/telegram_listener.py`
- SQLite storage: `app/storage/task_database.py`
- Build script: `build_exe.ps1`

## Common Commands
```powershell
cd /d F:\codex\video_proj
python -m pytest -q
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

## Source Expansion Checklist
1. Add `SourceSpec` in `app/core/source_registry.py` with host/url rules and parser binding.
2. Add parser in `app/parsers/`.
3. Verify URL filtering on home page still accepts the new source.
4. Add or update tests in `tests/test_app_core.py` and parser tests.
5. Run full pytest before packaging.

## Telegram Chain Troubleshooting
1. Verify bot settings are persisted in config.
2. Trigger manual refresh and inspect `telegram_events` and `download_tasks`.
3. Confirm `telegram_last_update_id` increments.
4. Verify mapped states in TG records:
   - received
   - downloading
   - downloaded
   - duplicate

## Packaging Rules
- Use `build_exe.ps1` as default release path.
- Keep single output name `video_downloader.exe`.
- Prefer overwrite in place and relaunch.
- Do not create extra executable variants unless requested.
