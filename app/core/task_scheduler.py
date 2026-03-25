from __future__ import annotations

import hashlib
import threading
from datetime import datetime

from PySide6.QtCore import QObject, Signal

from app.core.helpers import canonical_task_name, decorate_task_name, ensure_dir, make_url_task_id, pick_default_format
from app.core.log import setup_logger
from app.core.models import DownloadTask, TaskProgress, TaskStatus, VideoFormat, VideoInfo
from app.core.parser_manager import ParserManager
from app.core.settings_manager import SettingsManager
from app.core.task_manager import TaskManager
from app.storage.task_database import TaskDatabase


class TaskScheduler(QObject):
    log = Signal(str)

    def __init__(
        self,
        parser_manager: ParserManager,
        settings_manager: SettingsManager,
        task_manager: TaskManager,
        task_db: TaskDatabase,
    ) -> None:
        super().__init__()
        self._logger = setup_logger()
        self._parser_manager = parser_manager
        self._settings_manager = settings_manager
        self._task_manager = task_manager
        self._task_db = task_db
        self._run_lock = threading.Lock()
        self._run_running = False
        self._run_requested = False
        self._idle_event = threading.Event()
        self._idle_event.set()
        self._sync_lock = threading.Lock()
        self._sync_pending: dict[str, dict] = {}
        self._sync_running = False
        self._sync_idle_event = threading.Event()
        self._sync_idle_event.set()
        self._task_manager.task_added.connect(self._queue_task_sync)
        self._task_manager.task_updated.connect(self._queue_task_sync)
        self._task_manager.task_completed.connect(self._queue_task_sync)

    def restore_from_database(self) -> None:
        for row in self._task_db.list_incomplete_rows():
            if not int(row.get("download_created") or 0):
                continue
            task = self._task_db.row_to_task(row)
            if not task:
                continue
            if task.status == TaskStatus.COMPLETED:
                continue
            queue = task.status == TaskStatus.WAITING
            self._task_manager.import_task(task, queue=queue)
        self._sync_existing_manager_tasks()

    def submit_prepared_task(
        self,
        video: VideoInfo,
        fmt: VideoFormat,
        task_name: str,
        *,
        source: str,
        created_time: int | None = None,
        allow_duplicate: bool = False,
    ) -> tuple[DownloadTask, bool]:
        settings = self._settings_manager.settings
        task = self._build_task(
            video,
            fmt,
            ensure_dir(settings.download_path),
            task_name=task_name,
            source=source,
            created_time=created_time,
        )
        if not allow_duplicate and self._task_db.find_task_name_conflict(task.task_name, exclude_task_id=task.task_id):
            return task, False
        created = self._task_db.insert_prepared_task(
            task,
            source=source,
            created_time=created_time or self._now_ts(),
            download_created=0,
        )
        if not created:
            row = self._task_db.get_row(task.task_id)
            if row and self._can_create_renamed_duplicate(task, row):
                task.task_id = self._build_renamed_duplicate_task_id(task)
                if not allow_duplicate and self._task_db.find_task_name_conflict(
                    task.task_name,
                    exclude_task_id=task.task_id,
                ):
                    return task, False
                created = self._task_db.insert_prepared_task(
                    task,
                    source=source,
                    created_time=created_time or self._now_ts(),
                    download_created=0,
                )
            if created:
                _, activated = self._activate_task(task, allow_duplicate=allow_duplicate)
                return task, activated
            if allow_duplicate and row and str(row.get("status") or "") == "completed":
                self._task_db.update_prepared_task(task, source=source, download_created=0)
                created = True
            else:
                return task, False
        if created:
            _, activated = self._activate_task(task, allow_duplicate=allow_duplicate)
            return task, activated
        return task, False

    def submit_url(self, url: str, *, source: str) -> bool:
        task_id = make_url_task_id(url)
        created = self._task_db.insert_raw_task(
            task_id,
            url,
            source,
            self._now_ts(),
        )
        if created:
            self.run_once()
            return True

        row = self._task_db.get_row(task_id)
        if not row:
            return False
        status = str(row.get("status") or "").strip().lower()
        if status in {"failed", "canceled"}:
            if self._task_db.requeue_existing_task(
                task_id,
                source=source,
                created_time=self._now_ts(),
                status_text="等待重试",
            ):
                self.run_once()
                return True
        return False

    def run_once(self) -> None:
        self._request_background_run()

    def wait_for_idle(self, timeout: float = 10.0) -> bool:
        return self._idle_event.wait(timeout)

    def wait_for_sync_idle(self, timeout: float = 10.0) -> bool:
        return self._sync_idle_event.wait(timeout)

    def _request_background_run(self) -> None:
        with self._run_lock:
            self._run_requested = True
            if self._run_running:
                return
            self._run_running = True
            self._idle_event.clear()
        worker = threading.Thread(target=self._run_worker, daemon=True)
        worker.start()

    def _run_worker(self) -> None:
        try:
            while True:
                with self._run_lock:
                    if not self._run_requested:
                        self._run_running = False
                        self._idle_event.set()
                        return
                    self._run_requested = False
                self._run_pending_rows_once()
        except Exception:
            self._logger.exception("TaskScheduler background run failed")
            with self._run_lock:
                self._run_running = False
                self._idle_event.set()
            return

    def _run_pending_rows_once(self) -> None:
        rows = self._task_db.list_pending_rows()
        for row in rows:
            if row.get("video_json") and row.get("format_json"):
                task = self._task_db.row_to_task(row)
                if not task:
                    self._task_db.mark_parse_failure(str(row.get("id") or ""), "任务数据已损坏")
                    continue
                self._activate_task(task)
                continue
            self._prepare_raw_row(row)

    def _prepare_raw_row(self, row: dict) -> None:
        url = str(row.get("url") or "").strip()
        if not url:
            self._task_db.mark_parse_failure(str(row.get("id") or ""), "空链接")
            return
        settings = self._settings_manager.settings
        try:
            infos = self._parser_manager.parse_many(url, settings)
        except Exception as exc:
            message = str(exc)
            self._logger.exception("Parse failed for %s: %s", url, message)
            self.log.emit(f"解析失败: {url} -> {message}")
            self._task_db.mark_parse_failure(str(row.get("id") or ""), message)
            return
        if not infos:
            self._task_db.mark_parse_failure(str(row.get("id") or ""), "未解析到可下载视频")
            return

        prepared_tasks: list[DownloadTask] = []
        created_time = int(row.get("created_time") or self._now_ts())
        source = str(row.get("source") or "gui")
        for index, info in enumerate(infos):
            fmt = pick_default_format(info.formats, settings)
            task_id = str(row.get("id") or "") if index == 0 else make_url_task_id(url, video_id=info.video_id, format_id=fmt.format_id)
            task = self._build_task(
                info,
                fmt,
                ensure_dir(settings.download_path),
                task_name=info.title,
                source=source,
                created_time=created_time,
                task_id=task_id,
            )
            if self._task_db.find_task_name_conflict(task.task_name, exclude_task_id=task.task_id):
                if index == 0:
                    self._task_db.delete_task(task_id)
                continue
            if index == 0:
                self._task_db.update_prepared_task(task, source=source, download_created=0)
                prepared_tasks.append(task)
                continue
            inserted = self._task_db.insert_prepared_task(task, source=source, created_time=created_time, download_created=0)
            if inserted:
                prepared_tasks.append(task)

        for task in prepared_tasks:
            self._activate_task(task)

    def _activate_task(self, task: DownloadTask, *, allow_duplicate: bool = False) -> tuple[DownloadTask, bool]:
        queue = task.status == TaskStatus.WAITING
        imported, created = self._task_manager.import_task(task, queue=queue, allow_duplicate=allow_duplicate)
        if not created and not allow_duplicate:
            self._task_db.delete_task(task.task_id)
            return imported, False
        self._task_db.update_prepared_task(imported, source=imported.source, download_created=1)
        return imported, True

    def _queue_task_sync(self, payload: dict) -> None:
        task_id = str(payload.get("task_id") or "")
        if not task_id:
            return
        with self._sync_lock:
            self._sync_pending[task_id] = dict(payload)
            if self._sync_running:
                return
            self._sync_running = True
            self._sync_idle_event.clear()
        threading.Thread(target=self._sync_worker, daemon=True).start()

    def _sync_worker(self) -> None:
        try:
            while True:
                with self._sync_lock:
                    if not self._sync_pending:
                        self._sync_running = False
                        self._sync_idle_event.set()
                        return
                    pending = list(self._sync_pending.values())
                    self._sync_pending.clear()
                for payload in pending:
                    try:
                        task = DownloadTask.from_dict(payload)
                        self._task_db.update_prepared_task(task, source=task.source, download_created=1)
                    except Exception:
                        self._logger.exception(
                            "TaskScheduler payload sync failed for %s",
                            payload.get("task_id"),
                        )
        except Exception:
            self._logger.exception("TaskScheduler payload sync worker failed")
            with self._sync_lock:
                self._sync_running = False
                self._sync_idle_event.set()

    def _sync_existing_manager_tasks(self) -> None:
        for payload in self._task_manager.active_tasks():
            task = DownloadTask.from_dict(payload)
            row = self._task_db.get_row(task.task_id)
            if row is None:
                self._task_db.insert_prepared_task(
                    task,
                    source=task.source,
                    created_time=self._to_ts(task.created_at),
                    download_created=1,
                )

    def _build_task(
        self,
        video: VideoInfo,
        fmt: VideoFormat,
        output_dir: str,
        *,
        task_name: str,
        source: str,
        created_time: int | None = None,
        task_id: str | None = None,
    ) -> DownloadTask:
        created_at = self._from_ts(created_time or self._now_ts())
        return DownloadTask(
            task_id=task_id or make_url_task_id(video.source_url, video_id=video.video_id, format_id=fmt.format_id),
            video=video,
            selected_format=fmt,
            output_dir=output_dir,
            source=source,
            task_name=decorate_task_name((task_name or video.title).strip(), source, video),
            status=TaskStatus.WAITING,
            progress=TaskProgress(status_text=TaskStatus.WAITING.value),
            max_retries=max(0, self._settings_manager.settings.retry_times),
            created_at=created_at,
        )

    def _now_ts(self) -> int:
        return int(datetime.now().timestamp())

    def _from_ts(self, value: int) -> str:
        return datetime.fromtimestamp(int(value)).isoformat(timespec="seconds")

    def _to_ts(self, value: str) -> int:
        if not value:
            return self._now_ts()
        try:
            return int(datetime.fromisoformat(value).timestamp())
        except Exception:
            return self._now_ts()

    def _can_create_renamed_duplicate(self, task: DownloadTask, existing_row: dict) -> bool:
        desired = canonical_task_name(task.task_name)
        existing = canonical_task_name(str(existing_row.get("task_name") or existing_row.get("title") or ""))
        return bool(desired and existing and desired != existing)

    def _build_renamed_duplicate_task_id(self, task: DownloadTask) -> str:
        base = make_url_task_id(task.video.source_url, video_id=task.video.video_id, format_id=task.selected_format.format_id)
        suffix = hashlib.md5(canonical_task_name(task.task_name).encode("utf-8")).hexdigest()[:8]
        return f"{base}_{suffix}"
