from __future__ import annotations

import threading

import requests
from PySide6.QtCore import QObject, QTimer

from app.core.helpers import extract_video_urls, make_url_task_id
from app.core.log import setup_logger
from app.core.settings_manager import SettingsManager
from app.core.task_scheduler import TaskScheduler
from app.storage.task_database import TaskDatabase


class TelegramListener(QObject):
    def __init__(
        self,
        settings_manager: SettingsManager,
        task_db: TaskDatabase,
        scheduler: TaskScheduler,
    ) -> None:
        super().__init__()
        self._logger = setup_logger()
        self._settings_manager = settings_manager
        self._task_db = task_db
        self._scheduler = scheduler
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.poll_now)
        self._running = False
        self._settings_manager.changed.connect(lambda _payload: self.apply_settings())

    def apply_settings(self) -> None:
        settings = self._settings_manager.settings
        if not settings.telegram_bot_enabled or not settings.telegram_bot_token.strip():
            self._timer.stop()
            self._logger.info("Telegram listener disabled")
            return
        interval_ms = max(1, int(settings.telegram_poll_interval_minutes or 5)) * 60 * 1000
        if self._timer.interval() != interval_ms:
            self._timer.setInterval(interval_ms)
        if not self._timer.isActive():
            self._timer.start()
        self._logger.info(
            "Telegram listener enabled: interval=%s min allowed_user_id=%s",
            max(1, int(settings.telegram_poll_interval_minutes or 5)),
            str(settings.telegram_allowed_user_id or "").strip() or "*",
        )

    def poll_now(self) -> None:
        if self._running:
            return
        self._running = True
        worker = threading.Thread(target=self._poll_worker, daemon=True)
        worker.start()

    def _poll_worker(self) -> None:
        try:
            self._fetch_updates()
        finally:
            self._running = False

    def _fetch_updates(self) -> None:
        settings = self._settings_manager.settings
        token = settings.telegram_bot_token.strip()
        if not token:
            return
        allowed_id = str(settings.telegram_allowed_user_id or "").strip()
        offset = self._task_db.get_state_value("telegram_last_update_id", "0")
        try:
            last_update_id = int(offset or 0)
        except ValueError:
            last_update_id = 0

        url = f"https://api.telegram.org/bot{token}/getUpdates"
        params = {"timeout": 10, "offset": last_update_id + 1}
        try:
            response = requests.get(url, params=params, timeout=30)
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            self._logger.exception("Telegram getUpdates failed: %s", exc)
            return

        results = payload.get("result") or []
        self._logger.info("Telegram getUpdates ok: updates=%s offset=%s", len(results), last_update_id + 1)
        for item in results:
            update_id = int(item.get("update_id") or 0)
            message = item.get("message") or {}
            text = str(message.get("text") or "").strip()
            from_user = message.get("from") or {}
            user_id = str(from_user.get("id") or "")
            received_time = int(message.get("date") or 0)
            if allowed_id and user_id != allowed_id:
                self._logger.info("Ignore telegram message from unauthorized user: %s", user_id)
                last_update_id = max(last_update_id, update_id)
                continue
            urls = extract_video_urls(text)
            for task_url in urls:
                task_id = make_url_task_id(task_url)
                created = self._scheduler.submit_url(task_url, source="telegram")
                self._task_db.log_telegram_event(
                    update_id=update_id,
                    url=task_url,
                    user_id=user_id,
                    received_time=received_time,
                    result_status="received" if created else "duplicate",
                    task_id=task_id,
                    note="已接收，等待下载处理" if created else "重复链接，已忽略",
                )
                self._logger.info("Telegram task %s from %s created=%s", task_url, user_id or "unknown", created)
            last_update_id = max(last_update_id, update_id)

        self._task_db.set_state_value("telegram_last_update_id", str(last_update_id))
