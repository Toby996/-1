from __future__ import annotations

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication

from app.core.helpers import extract_video_urls
from app.core.log import setup_logger
from app.core.task_scheduler import TaskScheduler


class ClipboardListener(QObject):
    def __init__(self, scheduler: TaskScheduler) -> None:
        super().__init__()
        self._logger = setup_logger()
        self._scheduler = scheduler
        self._clipboard = QApplication.clipboard()
        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(350)
        self._debounce_timer.timeout.connect(self._process_clipboard)
        self._clipboard.dataChanged.connect(self._on_clipboard_changed)

    def _on_clipboard_changed(self) -> None:
        self._debounce_timer.start()

    def _process_clipboard(self) -> None:
        text = self._clipboard.text().strip()
        urls = tuple(extract_video_urls(text))
        if not urls:
            return
        for url in urls:
            created = self._scheduler.submit_url(url, source="clipboard")
            if created:
                self._logger.info("Clipboard task accepted: %s", url)
            else:
                self._logger.info("Clipboard task ignored (duplicate/active): %s", url)
