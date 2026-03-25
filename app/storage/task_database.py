from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.core.helpers import canonical_task_name
from app.core.app_paths import get_data_dir
from app.core.models import DownloadTask, TaskProgress, TaskStatus, VideoFormat, VideoInfo


class TaskDatabase:
    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path or (get_data_dir() / "tasks.db")
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def insert_raw_task(self, task_id: str, url: str, source: str, created_time: int) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO download_tasks (
                    id, url, title, platform, source, created_time, status, progress,
                    file_path, retry_count, download_created
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    url,
                    url,
                    "",
                    source,
                    created_time,
                    "pending",
                    0.0,
                    "",
                    0,
                    0,
                ),
            )
            conn.commit()
            return bool(cursor.rowcount)

    def insert_prepared_task(
        self,
        task: DownloadTask,
        *,
        source: str,
        created_time: int,
        download_created: int = 0,
    ) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO download_tasks (
                    id, url, title, platform, source, created_time, status, progress,
                    file_path, retry_count, download_created, task_name, output_dir,
                    video_json, format_json, status_text, error_message, completed_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.task_id,
                    task.video.source_url,
                    task.video.title,
                    task.video.platform,
                    source,
                    created_time,
                    self._db_status(task),
                    float(task.progress.percent),
                    task.file_path,
                    int(task.retries_done),
                    int(download_created),
                    task.task_name,
                    task.output_dir,
                    json.dumps(task.video.to_dict(), ensure_ascii=False),
                    json.dumps(task.selected_format.to_dict(), ensure_ascii=False),
                    task.progress.status_text,
                    task.error_message,
                    self._to_unix_time(task.completed_at),
                ),
            )
            conn.commit()
            return bool(cursor.rowcount)

    def update_prepared_task(
        self,
        task: DownloadTask,
        *,
        source: str,
        download_created: int = 1,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE download_tasks
                SET url = ?, title = ?, platform = ?, source = ?, status = ?, progress = ?,
                    file_path = ?, retry_count = ?, download_created = ?, task_name = ?,
                    output_dir = ?, video_json = ?, format_json = ?, status_text = ?,
                    error_message = ?, completed_time = ?
                WHERE id = ?
                """,
                (
                    task.video.source_url,
                    task.video.title,
                    task.video.platform,
                    source,
                    self._db_status(task),
                    float(task.progress.percent),
                    task.file_path,
                    int(task.retries_done),
                    int(download_created),
                    task.task_name,
                    task.output_dir,
                    json.dumps(task.video.to_dict(), ensure_ascii=False),
                    json.dumps(task.selected_format.to_dict(), ensure_ascii=False),
                    task.progress.status_text,
                    task.error_message,
                    self._to_unix_time(task.completed_at),
                    task.task_id,
                ),
            )
            conn.commit()

    def mark_download_created(self, task_id: str, value: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE download_tasks SET download_created = ? WHERE id = ?",
                (int(value), task_id),
            )
            conn.commit()

    def mark_parse_failure(self, task_id: str, message: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE download_tasks
                SET status = ?, download_created = 1, error_message = ?, status_text = ?
                WHERE id = ?
                """,
                ("failed", message, "解析失败", task_id),
            )
            conn.commit()

    def requeue_existing_task(
        self,
        task_id: str,
        *,
        source: str = "",
        created_time: int | None = None,
        status_text: str = "等待重试",
    ) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                UPDATE download_tasks
                SET status = 'pending',
                    progress = 0.0,
                    download_created = 0,
                    error_message = '',
                    status_text = ?,
                    retry_count = 0,
                    completed_time = 0,
                    source = CASE WHEN ? <> '' THEN ? ELSE source END,
                    created_time = CASE WHEN ? IS NOT NULL THEN ? ELSE created_time END
                WHERE id = ?
                """,
                (
                    status_text,
                    source,
                    source,
                    created_time,
                    int(created_time or 0),
                    task_id,
                ),
            )
            conn.commit()
            return bool(cursor.rowcount)

    def list_pending_rows(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT * FROM download_tasks
                WHERE download_created = 0
                ORDER BY created_time ASC
                """
            )
            return [dict(row) for row in cursor.fetchall()]

    def list_incomplete_rows(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT * FROM download_tasks
                WHERE status NOT IN ('completed', 'canceled')
                ORDER BY created_time ASC
                """
            )
            return [dict(row) for row in cursor.fetchall()]

    def list_completed_rows(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT * FROM download_tasks
                WHERE status = 'completed'
                ORDER BY completed_time DESC, created_time DESC
                """
            )
            return [dict(row) for row in cursor.fetchall()]

    def list_completed_payloads(
        self,
        *,
        date_prefix: str = "",
        limit: int = 500,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        query = [
            "SELECT * FROM download_tasks",
            "WHERE status = 'completed'",
        ]
        params: list[Any] = []
        time_range = self._date_prefix_range(date_prefix)
        if time_range:
            query.append("AND completed_time >= ? AND completed_time < ?")
            params.extend(time_range)
        query.append("ORDER BY completed_time DESC, created_time DESC")
        query.append("LIMIT ? OFFSET ?")
        params.extend([int(limit), int(offset)])
        with self._connect() as conn:
            cursor = conn.execute("\n".join(query), tuple(params))
            rows = [dict(row) for row in cursor.fetchall()]
        payloads: list[dict[str, Any]] = []
        for row in rows:
            payload = self.build_completed_payload(row)
            if payload:
                payloads.append(payload)
        return payloads

    def get_row(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            cursor = conn.execute(
                "SELECT * FROM download_tasks WHERE id = ?",
                (task_id,),
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    def find_task_name_conflict(
        self,
        task_name: str,
        *,
        exclude_task_id: str = "",
    ) -> dict[str, Any] | None:
        target = canonical_task_name(task_name)
        if not target:
            return None
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT id, task_name, title, status, source, created_time, completed_time
                FROM download_tasks
                WHERE status != 'canceled'
                ORDER BY completed_time DESC, created_time DESC
                """
            )
            for row in cursor.fetchall():
                payload = dict(row)
                if exclude_task_id and str(payload.get("id") or "") == exclude_task_id:
                    continue
                existing_name = canonical_task_name(str(payload.get("task_name") or payload.get("title") or ""))
                if existing_name and existing_name == target:
                    return payload
        return None

    def delete_task(self, task_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM download_tasks WHERE id = ?", (task_id,))
            conn.commit()

    def get_state_value(self, key: str, default: str = "") -> str:
        with self._connect() as conn:
            cursor = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,))
            row = cursor.fetchone()
        return str(row["value"]) if row and row["value"] is not None else default

    def set_state_value(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO app_state (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
            conn.commit()

    def log_telegram_event(
        self,
        *,
        update_id: int,
        url: str,
        user_id: str,
        received_time: int,
        result_status: str,
        task_id: str = "",
        note: str = "",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO telegram_events (
                    event_key, update_id, url, user_id, received_time,
                    result_status, task_id, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_key) DO UPDATE SET
                    result_status = excluded.result_status,
                    task_id = excluded.task_id,
                    note = excluded.note
                """,
                (
                    f"{int(update_id)}:{url}",
                    int(update_id),
                    url,
                    user_id,
                    int(received_time),
                    result_status,
                    task_id,
                    note,
                ),
            )
            conn.commit()

    def list_telegram_events(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT
                    e.update_id,
                    e.url,
                    e.user_id,
                    e.received_time,
                    e.result_status,
                    e.task_id,
                    e.note,
                    t.status AS task_status,
                    t.title AS task_title,
                    t.task_name AS task_name,
                    t.completed_time AS completed_time
                FROM telegram_events e
                LEFT JOIN download_tasks t ON t.id = e.task_id
                ORDER BY e.received_time DESC, e.update_id DESC
                LIMIT ?
                """,
                (int(limit),),
            )
            return [dict(row) for row in cursor.fetchall()]

    def list_telegram_activity(self, limit: int = 200) -> list[dict[str, Any]]:
        events = self.list_telegram_events(limit=limit)
        with self._connect() as conn:
            cursor = conn.execute(
                """
                SELECT
                    id AS task_id,
                    url,
                    status AS task_status,
                    title AS task_title,
                    task_name,
                    created_time,
                    completed_time,
                    error_message
                FROM download_tasks
                WHERE source = 'telegram'
                ORDER BY created_time DESC
                LIMIT ?
                """,
                (max(int(limit) * 5, 500),),
            )
            telegram_tasks = [dict(row) for row in cursor.fetchall()]

        tasks_by_id: dict[str, dict[str, Any]] = {}
        tasks_by_url: dict[str, list[dict[str, Any]]] = {}
        for row in telegram_tasks:
            task_id = str(row.get("task_id") or "")
            if task_id:
                tasks_by_id[task_id] = row
            url = str(row.get("url") or "")
            if not url:
                continue
            tasks_by_url.setdefault(url, []).append(row)

        merged: list[dict[str, Any]] = []
        seen_task_ids: set[str] = set()
        seen_event_keys: set[str] = set()

        for event in events:
            event_url = str(event.get("url") or "")
            event_task_id = str(event.get("task_id") or "")
            linked = list(tasks_by_url.get(event_url) or [])
            if not linked and event_task_id and event_task_id in tasks_by_id:
                linked = [tasks_by_id[event_task_id]]

            if event_task_id:
                seen_task_ids.add(event_task_id)
            for item in linked:
                linked_id = str(item.get("task_id") or "")
                if linked_id:
                    seen_task_ids.add(linked_id)

            status_code = self._telegram_activity_status(str(event.get("result_status") or ""), linked)
            task_name = self._telegram_activity_task_name(linked, event)
            note = str(event.get("note") or "").strip()
            if linked:
                linked_count = len(linked)
                failed_count = sum(1 for item in linked if str(item.get("task_status") or "") == "failed")
                downloading_count = sum(1 for item in linked if str(item.get("task_status") or "") == "downloading")
                completed_count = sum(1 for item in linked if str(item.get("task_status") or "") == "completed")
                summary = f"关联 {linked_count} 个下载任务"
                if status_code == "downloading":
                    summary += f"，下载中 {downloading_count}"
                elif status_code == "downloaded":
                    summary += f"，已完成 {completed_count}"
                if failed_count > 0:
                    summary += f"，失败 {failed_count}"
                note = f"{summary}；{note}" if note else summary

            completed_time = 0
            for item in linked:
                try:
                    completed_time = max(completed_time, int(item.get("completed_time") or 0))
                except (TypeError, ValueError):
                    continue
            if completed_time <= 0:
                try:
                    completed_time = int(event.get("completed_time") or 0)
                except (TypeError, ValueError):
                    completed_time = 0

            update_id = int(event.get("update_id") or 0)
            event_key = f"{update_id}:{event_url}"
            if event_key in seen_event_keys:
                continue
            seen_event_keys.add(event_key)
            merged.append(
                {
                    "update_id": update_id,
                    "url": event_url,
                    "user_id": str(event.get("user_id") or ""),
                    "received_time": int(event.get("received_time") or 0),
                    "result_status": str(event.get("result_status") or ""),
                    "task_id": event_task_id,
                    "note": note,
                    "task_status": status_code,
                    "task_title": str(event.get("task_title") or ""),
                    "task_name": task_name,
                    "completed_time": completed_time,
                }
            )

        for row in telegram_tasks:
            task_id = str(row.get("task_id") or "")
            if task_id and task_id in seen_task_ids:
                continue
            event_url = str(row.get("url") or "")
            status_code = self._telegram_activity_status("received", [row])
            merged.append(
                {
                    "update_id": 0,
                    "url": event_url,
                    "user_id": "",
                    "received_time": int(row.get("created_time") or 0),
                    "result_status": "received",
                    "task_id": task_id,
                    "note": str(row.get("error_message") or ""),
                    "task_status": status_code,
                    "task_title": str(row.get("task_title") or ""),
                    "task_name": self._telegram_activity_task_name([row], row),
                    "completed_time": int(row.get("completed_time") or 0),
                }
            )

        merged.sort(key=lambda item: (int(item.get("received_time") or 0), int(item.get("update_id") or 0)), reverse=True)
        return merged[: int(limit)]

    def _telegram_activity_status(self, event_status: str, task_rows: list[dict[str, Any]]) -> str:
        status = str(event_status or "").strip().lower()
        if status == "duplicate":
            return "duplicate"
        if not task_rows:
            return "received"
        task_statuses = [str(item.get("task_status") or "").strip().lower() for item in task_rows]
        if any(item == "downloading" for item in task_statuses):
            return "downloading"
        if task_statuses and all(item == "completed" for item in task_statuses):
            return "downloaded"
        return "received"

    def _telegram_activity_task_name(self, task_rows: list[dict[str, Any]], fallback: dict[str, Any]) -> str:
        if not task_rows:
            return str(fallback.get("task_name") or fallback.get("task_title") or "")
        names = []
        for item in task_rows:
            name = str(item.get("task_name") or item.get("task_title") or "").strip()
            if name:
                names.append(name)
        if not names:
            return str(fallback.get("task_name") or fallback.get("task_title") or "")
        first = names[0]
        if len(names) == 1:
            return first
        return f"{first} 等{len(names)}个任务"

    def row_to_task(self, row: dict[str, Any]) -> DownloadTask | None:
        video_payload = self._loads_dict(row.get("video_json"))
        format_payload = self._loads_dict(row.get("format_json"))
        if not video_payload or not format_payload:
            return None

        task = DownloadTask(
            task_id=str(row.get("id") or ""),
            video=VideoInfo.from_dict(video_payload),
            selected_format=VideoFormat.from_dict(format_payload),
            output_dir=str(row.get("output_dir") or ""),
            task_name=str(row.get("task_name") or video_payload.get("title") or ""),
            retries_done=int(row.get("retry_count") or 0),
            error_message=str(row.get("error_message") or ""),
            file_path=str(row.get("file_path") or ""),
            created_at=self._from_unix_time(row.get("created_time")),
            completed_at=self._from_unix_time(row.get("completed_time")),
            source=str(row.get("source") or "gui"),
        )
        task.progress = TaskProgress(
            percent=float(row.get("progress") or 0.0),
            downloaded_text="-",
            total_text="-",
            status_text=str(row.get("status_text") or ""),
        )
        status = str(row.get("status") or "pending")
        if status == "downloading":
            task.status = TaskStatus.WAITING
            task.progress.status_text = task.progress.status_text or "等待继续"
        elif status == "paused":
            task.status = TaskStatus.PAUSED
            task.progress.status_text = task.progress.status_text or "暂停"
        elif status == "failed":
            task.status = TaskStatus.FAILED
            task.progress.status_text = task.progress.status_text or "失败"
        elif status == "completed":
            task.status = TaskStatus.COMPLETED
            task.progress.percent = 100.0
            task.progress.status_text = task.progress.status_text or "已完成"
        elif status == "canceled":
            task.status = TaskStatus.CANCELED
            task.progress.status_text = task.progress.status_text or "已取消"
        else:
            task.status = TaskStatus.WAITING
            task.progress.status_text = task.progress.status_text or "等待"
        return task

    def build_completed_payload(self, row: dict[str, Any]) -> dict[str, Any] | None:
        task = self.row_to_task(row)
        if not task:
            return None
        payload = task.to_dict()
        payload["progress"]["percent"] = float(row.get("progress") or payload["progress"].get("percent") or 0.0)
        return payload

    def _init_schema(self) -> None:
        with self._connect() as conn:
            self._apply_pragmas(conn)
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS download_tasks (
                    id TEXT PRIMARY KEY,
                    url TEXT,
                    title TEXT,
                    platform TEXT,
                    source TEXT,
                    created_time INTEGER,
                    status TEXT,
                    progress REAL,
                    file_path TEXT,
                    retry_count INTEGER,
                    download_created INTEGER,
                    task_name TEXT,
                    output_dir TEXT,
                    video_json TEXT,
                    format_json TEXT,
                    status_text TEXT,
                    error_message TEXT,
                    completed_time INTEGER
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_download_tasks_status_created ON download_tasks(status, created_time)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_download_tasks_download_created ON download_tasks(download_created, created_time)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_download_tasks_source_created ON download_tasks(source, created_time)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_download_tasks_completed_time ON download_tasks(completed_time DESC)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_state (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS telegram_events (
                    event_key TEXT PRIMARY KEY,
                    update_id INTEGER,
                    url TEXT,
                    user_id TEXT,
                    received_time INTEGER,
                    result_status TEXT,
                    task_id TEXT,
                    note TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_telegram_events_received_time ON telegram_events(received_time DESC)"
            )
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        self._apply_pragmas(conn)
        return conn

    def _apply_pragmas(self, conn: sqlite3.Connection) -> None:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")

    def _loads_dict(self, raw: Any) -> dict[str, Any]:
        try:
            payload = json.loads(str(raw or ""))
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    def _db_status(self, task: DownloadTask) -> str:
        mapping = {
            "等待": "pending",
            "下载中": "downloading",
            "暂停": "paused",
            "失败": "failed",
            "已完成": "completed",
            "已取消": "canceled",
        }
        return mapping.get(task.status.value, "pending")

    def _date_prefix_range(self, value: str) -> tuple[int, int] | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            start = datetime.strptime(text, "%Y-%m-%d")
        except ValueError:
            return None
        end = start + timedelta(days=1)
        return int(start.timestamp()), int(end.timestamp())

    def _to_unix_time(self, value: str) -> int:
        if not value:
            return 0
        try:
            from datetime import datetime

            return int(datetime.fromisoformat(value).timestamp())
        except Exception:
            return 0

    def _from_unix_time(self, value: Any) -> str:
        try:
            stamp = int(value or 0)
        except (TypeError, ValueError):
            return ""
        if stamp <= 0:
            return ""
        from datetime import datetime

        return datetime.fromtimestamp(stamp).isoformat(timespec="seconds")
