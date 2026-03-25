from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass
from datetime import datetime
from datetime import time as dt_time
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QObject, Signal

from app.core.helpers import canonical_task_name, ensure_dir, format_bytes, make_task_id, sanitize_name
from app.core.log import setup_logger
from app.core.models import DownloadTask, TaskProgress, TaskStatus, VideoFormat, VideoInfo
from app.core.settings_manager import SettingsManager
from app.executors.direct_executor import DirectExecutor
from app.executors.exceptions import DownloadCancelled, DownloadPaused
from app.executors.m3u8_executor import M3U8Executor
from app.executors.ytdlp_executor import YtDlpExecutor
from app.storage.history_store import HistoryStore
from app.storage.task_state_store import TaskStateStore


@dataclass
class _RunningControl:
    thread: threading.Thread
    cancel_event: threading.Event
    pause_event: threading.Event


class TaskManager(QObject):
    task_added = Signal(dict)
    task_updated = Signal(dict)
    task_completed = Signal(dict)
    history_loaded = Signal(list)
    message = Signal(str)

    def __init__(
        self,
        settings_manager: SettingsManager,
        history_store: HistoryStore | None = None,
        task_state_store: TaskStateStore | None = None,
        *,
        restore_state: bool = True,
    ) -> None:
        super().__init__()
        self._logger = setup_logger()
        self._settings_manager = settings_manager
        self._history_store = history_store or HistoryStore()
        self._task_state_store = task_state_store or TaskStateStore()
        self._tasks: dict[str, DownloadTask] = {}
        self._queue: list[str] = []
        self._running: dict[str, _RunningControl] = {}
        self._lock = threading.Lock()
        self._persist_lock = threading.Lock()
        self._persist_pending: dict | None = None
        self._persist_running = False
        self._persist_idle_event = threading.Event()
        self._persist_idle_event.set()
        if restore_state:
            self._restore_active_tasks()
        self._history_cache = self._history_store.load()
        self.history_loaded.emit(self._history_cache)
        self._schedule()

    def enqueue(
        self,
        video: VideoInfo,
        fmt: VideoFormat,
        output_dir: str,
        *,
        task_name: str | None = None,
        allow_duplicate: bool = False,
    ) -> tuple[DownloadTask, bool]:
        with self._lock:
            task_name = (task_name or video.title or f"{video.platform}_{video.video_id}").strip()
            if not allow_duplicate:
                existing = self._find_duplicate(video, fmt, task_name)
                if existing:
                    return existing, False
            settings = self._settings_manager.settings
            task = DownloadTask(
                task_id=make_task_id(),
                video=video,
                selected_format=fmt,
                output_dir=ensure_dir(output_dir),
                task_name=task_name,
                status=TaskStatus.WAITING,
                progress=TaskProgress(status_text=TaskStatus.WAITING.value),
                max_retries=max(0, settings.retry_times),
            )
            self._tasks[task.task_id] = task
            self._queue.append(task.task_id)
        self._persist_active_state()
        self.task_added.emit(task.to_dict())
        self._schedule()
        return task, True

    def import_task(
        self,
        task: DownloadTask,
        *,
        queue: bool = True,
        allow_duplicate: bool = False,
    ) -> tuple[DownloadTask, bool]:
        with self._lock:
            existing = self._tasks.get(task.task_id)
            if existing:
                if allow_duplicate and existing.status in (TaskStatus.COMPLETED, TaskStatus.CANCELED):
                    self._tasks[task.task_id] = task
                    if queue and task.status == TaskStatus.WAITING and task.task_id not in self._queue:
                        self._queue.append(task.task_id)
                    return task, True
                return existing, False
            duplicate = self._find_duplicate(task.video, task.selected_format, task.task_name or task.video.title)
            if duplicate and not allow_duplicate:
                return duplicate, False
            self._tasks[task.task_id] = task
            if queue and task.status == TaskStatus.WAITING and task.task_id not in self._queue:
                self._queue.append(task.task_id)
        self._persist_active_state()
        self.task_added.emit(task.to_dict())
        if queue:
            self._schedule()
        return task, True

    def has_task(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self._tasks

    def rename_task(self, task_id: str, task_name: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            cleaned = (task_name or "").strip()
            if cleaned:
                task.task_name = cleaned
        self._persist_active_state()
        self._emit_update(task_id)

    def pause_task(self, task_id: str) -> None:
        should_emit = False
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            control = self._running.get(task_id)
            if control:
                control.pause_event.set()
                should_emit = True
            elif task.status == TaskStatus.WAITING:
                task.status = TaskStatus.PAUSED
                task.progress.status_text = TaskStatus.PAUSED.value
                self._remove_from_queue(task_id)
                should_emit = True
        if not should_emit:
            return
        self._persist_active_state()
        self._emit_update(task_id)

    def resume_task(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            if task.status not in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELED):
                return
            task.status = TaskStatus.WAITING
            task.error_message = ""
            task.progress.status_text = TaskStatus.WAITING.value
            if task_id not in self._queue:
                self._queue.append(task_id)
        self._persist_active_state()
        self._emit_update(task_id)
        self._schedule()

    def cancel_task(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            control = self._running.get(task_id)
            if control:
                control.cancel_event.set()
                return
            self._remove_from_queue(task_id)
            task.status = TaskStatus.CANCELED
            task.progress.status_text = TaskStatus.CANCELED.value
        self._persist_active_state()
        self._emit_update(task_id)

    def start_all(self) -> None:
        with self._lock:
            for task in self._tasks.values():
                if task.status in (TaskStatus.PAUSED, TaskStatus.FAILED):
                    task.status = TaskStatus.WAITING
                    task.progress.status_text = TaskStatus.WAITING.value
                    if task.task_id not in self._queue:
                        self._queue.append(task.task_id)
        self._persist_active_state()
        for task_id in list(self._tasks.keys()):
            self._emit_update(task_id)
        self._schedule()

    def tick(self) -> None:
        self._schedule()

    def pause_all(self) -> None:
        with self._lock:
            running_ids = list(self._running.keys())
            waiting_ids = list(self._queue)
        for tid in running_ids:
            self.pause_task(tid)
        for tid in waiting_ids:
            self.pause_task(tid)

    def prepare_for_shutdown(self) -> None:
        with self._lock:
            for task_id, control in self._running.items():
                control.pause_event.set()
                task = self._tasks.get(task_id)
                if not task:
                    continue
                task.status = TaskStatus.WAITING
                task.progress.status_text = "等待恢复"
            for task_id in list(self._queue):
                task = self._tasks.get(task_id)
                if not task:
                    continue
                task.status = TaskStatus.WAITING
                if not task.progress.status_text or task.progress.status_text == TaskStatus.PAUSED.value:
                    task.progress.status_text = TaskStatus.WAITING.value
        self._persist_active_state(force=True)

    def active_tasks(self) -> list[dict]:
        with self._lock:
            values = [
                task.to_dict()
                for task in self._tasks.values()
                if task.status in (TaskStatus.WAITING, TaskStatus.DOWNLOADING, TaskStatus.PAUSED, TaskStatus.FAILED)
            ]
        values.sort(key=lambda x: x["created_at"], reverse=True)
        return values

    def completed_tasks(self) -> list[dict]:
        with self._lock:
            values = [task.to_dict() for task in self._tasks.values() if task.status == TaskStatus.COMPLETED]
        values.sort(key=lambda x: x["completed_at"], reverse=True)
        history = self._history_store.load()
        merged: list[dict] = []
        seen_task_ids: set[str] = set()
        for item in values + history:
            task_id = str(item.get("task_id") or "")
            if task_id:
                if task_id in seen_task_ids:
                    continue
                seen_task_ids.add(task_id)
            merged.append(item)
        return merged

    def _schedule(self) -> None:
        with self._lock:
            if not self._can_schedule_now():
                return
            max_concurrent = max(1, int(self._settings_manager.settings.max_concurrent_tasks or 1))
            capacity = max_concurrent - len(self._running)
            if capacity <= 0:
                return
            to_start: list[str] = []
            for tid in list(self._queue):
                if len(to_start) >= capacity:
                    break
                task = self._tasks.get(tid)
                if not task:
                    self._queue.remove(tid)
                    continue
                if task.status != TaskStatus.WAITING:
                    self._queue.remove(tid)
                    continue
                to_start.append(tid)

        for task_id in to_start:
            self._start_task(task_id)

    def _start_task(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task.status != TaskStatus.WAITING:
                return
            self._remove_from_queue(task_id)
            cancel_event = threading.Event()
            pause_event = threading.Event()
            thread = threading.Thread(
                target=self._run_task,
                args=(task_id, cancel_event, pause_event),
                daemon=True,
            )
            self._running[task_id] = _RunningControl(thread=thread, cancel_event=cancel_event, pause_event=pause_event)
            task.status = TaskStatus.DOWNLOADING
            task.progress.status_text = TaskStatus.DOWNLOADING.value
        self._emit_update(task_id)
        thread.start()

    def _run_task(self, task_id: str, cancel_event: threading.Event, pause_event: threading.Event) -> None:
        task = self._tasks.get(task_id)
        if not task:
            return
        settings = self._settings_manager.settings
        if task.selected_format.protocol == "m3u8" or task.video.platform == "m3u8":
            executor = M3U8Executor()
        elif task.selected_format.protocol == "direct" or task.selected_format.raw.get("source") == "savetwitter":
            executor = DirectExecutor()
        else:
            executor = YtDlpExecutor()

        def progress_cb(payload: dict) -> None:
            with self._lock:
                current = self._tasks.get(task_id)
                if not current:
                    return
                current.progress.percent = float(payload.get("percent", current.progress.percent))
                current.progress.speed_text = str(payload.get("speed_text", current.progress.speed_text))
                current.progress.eta_text = str(payload.get("eta_text", current.progress.eta_text))
                current.progress.downloaded_text = str(payload.get("downloaded_text", current.progress.downloaded_text))
                current.progress.total_text = str(payload.get("total_text", current.progress.total_text))
                current.progress.status_text = str(payload.get("status_text", current.progress.status_text))
            self._emit_update(task_id)

        try:
            output_path = executor.download(task, settings, cancel_event, pause_event, progress_cb)
            with self._lock:
                current = self._tasks.get(task_id)
                if current:
                    current.status = TaskStatus.COMPLETED
                    current.file_path = output_path
                    current.error_message = ""
                    current.progress.percent = 100.0
                    try:
                        file_size = Path(output_path).stat().st_size
                        size_text = format_bytes(file_size)
                        current.progress.downloaded_text = size_text
                        current.progress.total_text = size_text
                    except OSError:
                        pass
                    current.progress.status_text = TaskStatus.COMPLETED.value
                    current.completed_at = datetime.now().isoformat(timespec="seconds")
                    self._history_store.append_task(current)
        except DownloadPaused:
            with self._lock:
                current = self._tasks.get(task_id)
                if current:
                    current.status = TaskStatus.PAUSED
                    current.progress.status_text = TaskStatus.PAUSED.value
        except DownloadCancelled:
            with self._lock:
                current = self._tasks.get(task_id)
                if current:
                    current.status = TaskStatus.CANCELED
                    current.progress.status_text = TaskStatus.CANCELED.value
        except Exception as exc:
            self._logger.exception("Task %s failed: %s", task_id, exc)
            retry_again = False
            with self._lock:
                current = self._tasks.get(task_id)
                if current:
                    current.error_message = str(exc)
                    if current.retries_done < current.max_retries:
                        current.retries_done += 1
                        current.status = TaskStatus.WAITING
                        current.progress.status_text = f"失败重试 {current.retries_done}/{current.max_retries}"
                        self._queue.append(task_id)
                        retry_again = True
                    else:
                        current.status = TaskStatus.FAILED
                        current.progress.status_text = TaskStatus.FAILED.value
            self.message.emit(f"任务失败: {exc}")
            if retry_again:
                self.message.emit(f"任务重试中: {task.video.title}")
        finally:
            with self._lock:
                self._running.pop(task_id, None)
            self._emit_update(task_id)
            current = self._tasks.get(task_id)
            if current and current.status == TaskStatus.COMPLETED:
                self.task_completed.emit(current.to_dict())
            self._schedule()

    def _emit_update(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            payload = task.to_dict()
        self.task_updated.emit(payload)
        self._persist_active_state()

    def _remove_from_queue(self, task_id: str) -> None:
        if task_id in self._queue:
            self._queue = [tid for tid in self._queue if tid != task_id]

    def _find_duplicate(self, video: VideoInfo, fmt: VideoFormat, task_name: str) -> DownloadTask | None:
        target_name = canonical_task_name(task_name)
        key = f"{video.platform}:{video.video_id}:{fmt.format_id}:{target_name}"
        for task in self._tasks.values():
            existing_key = (
                f"{task.video.platform}:{task.video.video_id}:{task.selected_format.format_id}:"
                f"{canonical_task_name(task.task_name or task.video.title)}"
            )
            existing_name = canonical_task_name(task.task_name or task.video.title)
            if task.status == TaskStatus.CANCELED:
                continue
            if existing_key == key or (target_name and existing_name == target_name):
                return task
        if target_name:
            for item in self._history_store.load():
                existing_name = canonical_task_name(
                    str(item.get("task_name") or item.get("video", {}).get("title") or "")
                )
                if existing_name != target_name:
                    continue
                try:
                    return DownloadTask.from_dict(item)
                except Exception:
                    return DownloadTask(
                        task_id=str(item.get("task_id") or ""),
                        video=VideoInfo.from_dict(item.get("video") or {}),
                        selected_format=VideoFormat.from_dict(item.get("selected_format") or {}),
                        output_dir=str(item.get("output_dir") or ""),
                        task_name=str(item.get("task_name") or item.get("video", {}).get("title") or ""),
                    )
        return None

    def _restore_active_tasks(self) -> None:
        payload = self._task_state_store.load()
        task_items = payload.get("tasks") or []
        queued_ids = [str(x) for x in payload.get("queue") or [] if str(x)]
        running_ids = [str(x) for x in payload.get("running") or [] if str(x)]
        restored_tasks: dict[str, DownloadTask] = {}
        for item in task_items:
            if not isinstance(item, dict):
                continue
            try:
                task = DownloadTask.from_dict(item)
            except Exception:
                continue
            if (
                not task.task_id
                or task.status in (TaskStatus.COMPLETED, TaskStatus.CANCELED)
                or not self._is_valid_restored_task(task)
            ):
                continue
            if task.status == TaskStatus.DOWNLOADING:
                task.status = TaskStatus.WAITING
                if task.progress.percent > 0:
                    task.progress.status_text = "等待继续"
                else:
                    task.progress.status_text = TaskStatus.WAITING.value
            elif not task.progress.status_text:
                task.progress.status_text = task.status.value
            restored_tasks[task.task_id] = task

        manifest_tasks = self._recover_tasks_from_manifests(restored_tasks)
        for task in manifest_tasks:
            restored_tasks.setdefault(task.task_id, task)

        if not restored_tasks:
            self._task_state_store.save({"tasks": [], "queue": [], "running": []})
            return

        queue: list[str] = []
        for task_id in running_ids + queued_ids:
            task = restored_tasks.get(task_id)
            if not task or task.status != TaskStatus.WAITING or task_id in queue:
                continue
            queue.append(task_id)
        for task_id, task in restored_tasks.items():
            if task.status == TaskStatus.WAITING and task_id not in queue:
                queue.append(task_id)

        self._tasks.update(restored_tasks)
        self._queue = queue
        self._persist_active_state(force=True)

    def wait_for_persist_idle(self, timeout: float = 10.0) -> bool:
        return self._persist_idle_event.wait(timeout)

    def _persist_active_state(self, *, force: bool = False) -> None:
        payload = self._build_active_state_payload()
        if force:
            self.wait_for_persist_idle(2.0)
            self._task_state_store.save(payload)
            self._persist_idle_event.set()
            return
        with self._persist_lock:
            self._persist_pending = payload
            if self._persist_running:
                return
            self._persist_running = True
            self._persist_idle_event.clear()
        threading.Thread(target=self._persist_worker, daemon=True).start()

    def _build_active_state_payload(self) -> dict:
        with self._lock:
            queue_ids = [tid for tid in self._queue if tid in self._tasks]
            running_ids = [tid for tid in self._running.keys() if tid in self._tasks]
            active_tasks = [
                task.to_dict()
                for task in self._tasks.values()
                if task.status in (TaskStatus.WAITING, TaskStatus.DOWNLOADING, TaskStatus.PAUSED, TaskStatus.FAILED)
            ]
        return {
            "tasks": active_tasks,
            "queue": queue_ids,
            "running": running_ids,
        }

    def _persist_worker(self) -> None:
        try:
            while True:
                with self._persist_lock:
                    payload = self._persist_pending
                    self._persist_pending = None
                if payload is not None:
                    self._task_state_store.save(payload)
                with self._persist_lock:
                    if self._persist_pending is None:
                        self._persist_running = False
                        self._persist_idle_event.set()
                        return
        except Exception:
            self._logger.exception("TaskManager state persistence failed")
            with self._persist_lock:
                self._persist_running = False
                self._persist_idle_event.set()

    def _is_valid_restored_task(self, task: DownloadTask) -> bool:
        output_dir = Path(task.output_dir)
        if output_dir.exists():
            return True
        if task.progress.percent > 0:
            return True
        return self._resume_artifact_exists(task)

    def _resume_artifact_exists(self, task: DownloadTask) -> bool:
        if not task.output_dir:
            return False
        output_dir = Path(task.output_dir)
        stem = self._build_task_stem(task)
        part_dir = output_dir / f".{stem}_parts"
        if part_dir.exists():
            return True
        if any(output_dir.glob(f"{stem}.part")):
            return True
        return False

    def _build_task_stem(self, task: DownloadTask) -> str:
        return sanitize_name(f"{task.task_name or task.video.title}_{task.selected_format.quality_label or 'best'}")

    def _recover_tasks_from_manifests(self, restored_tasks: dict[str, DownloadTask]) -> list[DownloadTask]:
        output_dir = Path(self._settings_manager.settings.download_path)
        if not output_dir.exists():
            return []

        known_urls: set[str] = set()
        known_stems: set[str] = set()
        for task in restored_tasks.values():
            raw_url = str(task.selected_format.raw.get("download_url") or task.selected_format.url or "").strip()
            if raw_url:
                known_urls.add(raw_url)
            known_stems.add(self._build_task_stem(task))
        for item in self._history_store.load():
            selected = item.get("selected_format") or {}
            raw = selected.get("raw") or {}
            raw_url = str(raw.get("download_url") or selected.get("url") or "").strip()
            if raw_url:
                known_urls.add(raw_url)
            task_name = str(item.get("task_name") or item.get("video", {}).get("title") or "").strip()
            quality = str(selected.get("quality_label") or "best").strip()
            if task_name:
                known_stems.add(sanitize_name(f"{task_name}_{quality}"))

        recovered: list[tuple[float, DownloadTask]] = []
        for manifest_path in output_dir.glob(".*_parts/manifest.json"):
            task = self._build_manifest_recovery_task(manifest_path, known_urls, known_stems)
            if not task:
                continue
            known_urls.add(str(task.selected_format.raw.get("download_url") or ""))
            known_stems.add(self._build_task_stem(task))
            try:
                marker = manifest_path.stat().st_mtime
            except OSError:
                marker = 0.0
            recovered.append((marker, task))

        recovered.sort(key=lambda item: item[0])
        return [task for _, task in recovered]

    def _build_manifest_recovery_task(
        self,
        manifest_path: Path,
        known_urls: set[str],
        known_stems: set[str],
    ) -> DownloadTask | None:
        part_dir = manifest_path.parent
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return None

        url = str(payload.get("url") or "").strip()
        total = int(payload.get("total") or 0)
        if not url:
            return None

        stem = part_dir.name
        if stem.startswith("."):
            stem = stem[1:]
        if stem.endswith("_parts"):
            stem = stem[:-6]
        stem = sanitize_name(stem)
        if not stem or stem in known_stems or url in known_urls:
            return None

        output_dir = part_dir.parent
        if self._has_completed_output(output_dir, stem, total):
            return None

        downloaded = sum(part.stat().st_size for part in part_dir.glob("*.part") if part.is_file())
        if downloaded <= 0:
            return None

        quality = self._extract_quality_from_stem(stem)
        task_name = stem[: -(len(quality) + 1)] if quality and stem.endswith(f"_{quality}") else stem
        ext = self._guess_ext(url)
        task_id = hashlib.sha1(f"{output_dir}|{stem}|{url}".encode("utf-8")).hexdigest()[:12]
        progress = TaskProgress(
            percent=(downloaded / total * 100.0) if total > 0 else 0.0,
            downloaded_text=format_bytes(downloaded),
            total_text=format_bytes(total) if total > 0 else "-",
            status_text="等待继续",
        )
        return DownloadTask(
            task_id=task_id,
            video=VideoInfo(
                platform="twitter",
                source_url=url,
                video_id=stem,
                title=task_name,
                uploader=task_name.split("_", 1)[0] if "_" in task_name else task_name,
                formats=[],
                extra={"recovered_from_manifest": True},
            ),
            selected_format=VideoFormat(
                format_id=f"recovered-{quality or 'best'}",
                quality_label=quality or "恢复任务",
                ext=ext,
                protocol="direct",
                url=url,
                raw={"download_url": url, "source": "manifest_recovery"},
            ),
            output_dir=str(output_dir),
            task_name=task_name,
            status=TaskStatus.WAITING,
            progress=progress,
            created_at=datetime.fromtimestamp(manifest_path.stat().st_mtime).isoformat(timespec="seconds"),
        )

    def _has_completed_output(self, output_dir: Path, stem: str, expected_total: int) -> bool:
        matches = list(output_dir.glob(f"{stem}.*"))
        if not matches:
            return False
        if expected_total <= 0:
            return True
        for path in matches:
            try:
                if path.is_file() and path.stat().st_size >= expected_total:
                    return True
            except OSError:
                continue
        return False

    def _extract_quality_from_stem(self, stem: str) -> str:
        matched = re.search(r"_([0-9]{3,4}p)$", stem)
        if matched:
            return matched.group(1)
        return ""

    def _guess_ext(self, url: str) -> str:
        leaf = Path(urlparse(url).path).name
        if "." in leaf:
            return leaf.rsplit(".", 1)[-1].lower()
        return "mp4"

    def _can_schedule_now(self) -> bool:
        settings = self._settings_manager.settings
        if settings.schedule_mode != "scheduled":
            return True
        try:
            start = dt_time.fromisoformat(settings.schedule_start)
            end = dt_time.fromisoformat(settings.schedule_end)
        except Exception:
            return True
        now = datetime.now().time().replace(second=0, microsecond=0)
        if start <= end:
            return start <= now <= end
        return now >= start or now <= end
