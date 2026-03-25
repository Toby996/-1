from __future__ import annotations

import os
import subprocess
from datetime import datetime

from PySide6.QtCore import QDate, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.models import TaskStatus
from app.core.task_manager import TaskManager
from app.storage.task_database import TaskDatabase


def _display_task_status(raw_status: str) -> str:
    mapping = {
        "received": "已接收",
        "queued": "已接收",
        "pending": "已接收",
        "downloading": "下载中",
        "downloaded": "已下载",
        "completed": "已下载",
        "duplicate": "重复",
        "paused": "已接收",
        "failed": "已接收",
        "canceled": "已接收",
    }
    return mapping.get(str(raw_status or "").strip(), str(raw_status or "").strip() or "-")


class TelegramRecordsDialog(QDialog):
    def __init__(self, task_db: TaskDatabase, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._task_db = task_db
        self.setWindowTitle("Telegram 任务记录")
        self.resize(980, 520)
        self._build_ui()
        self.reload()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.addWidget(QLabel("展示最近 200 条 Telegram 收件记录"))
        toolbar.addStretch(1)
        refresh_btn = QPushButton("刷新")
        refresh_btn.clicked.connect(self.reload)
        toolbar.addWidget(refresh_btn)

        self.table = QTableWidget(0, 5)
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalHeaderLabels(["接收时间", "链接", "当前状态", "任务名称", "说明"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)

        root.addLayout(toolbar)
        root.addWidget(self.table, 1)

    def reload(self) -> None:
        items = self._task_db.list_telegram_activity(limit=200)
        self.table.setRowCount(0)
        for row, item in enumerate(items):
            self.table.insertRow(row)
            received_at = self._format_time(item.get("received_time"))
            url = str(item.get("url") or "")
            task_name = str(item.get("task_name") or item.get("task_title") or "")
            raw_status = str(item.get("task_status") or item.get("result_status") or "")
            note = str(item.get("note") or "")
            if raw_status == "completed" and item.get("completed_time"):
                note = f"完成于 {self._format_time(item.get('completed_time'))}"
            self._set_item(row, 0, received_at)
            self._set_item(row, 1, url, tooltip=url)
            self._set_item(row, 2, _display_task_status(raw_status))
            self._set_item(row, 3, task_name or "-")
            self._set_item(row, 4, note or "-")

    def _set_item(self, row: int, col: int, text: str, *, tooltip: str = "") -> None:
        item = QTableWidgetItem(text)
        if tooltip:
            item.setToolTip(tooltip)
        self.table.setItem(row, col, item)

    def _format_time(self, value: object) -> str:
        try:
            stamp = int(value or 0)
        except (TypeError, ValueError):
            return "-"
        if stamp <= 0:
            return "-"
        return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S")


class TasksPage(QWidget):
    redownload_request = Signal(dict)
    refresh_telegram_request = Signal()
    auto_shutdown_arm_request = Signal()
    auto_shutdown_cancel_request = Signal()
    log = Signal(str)

    def __init__(self, task_manager: TaskManager, task_db: TaskDatabase) -> None:
        super().__init__()
        self._task_manager = task_manager
        self._task_db = task_db
        self._active_row_map: dict[str, int] = {}
        self._pending_active_updates: dict[str, dict] = {}
        self._pending_completed_reload = False
        self._completed_filter_date = QDate.currentDate()
        self._completed_filter_enabled = True
        self._syncing_shutdown_controls = False
        self._active_update_timer = QTimer(self)
        self._active_update_timer.setSingleShot(True)
        self._active_update_timer.setInterval(120)
        self._active_update_timer.timeout.connect(self._flush_active_updates)
        self._completed_reload_timer = QTimer(self)
        self._completed_reload_timer.setSingleShot(True)
        self._completed_reload_timer.setInterval(180)
        self._completed_reload_timer.timeout.connect(self._flush_completed_reload)
        self._build_ui()
        self._bind_signals()
        self.reload()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        self.tabs = QTabWidget()

        # Active tab: tabs on top, toolbar inside active page (below tab bar).
        active_wrap = QWidget()
        active_layout = QVBoxLayout(active_wrap)
        active_layout.setContentsMargins(0, 0, 0, 0)
        active_layout.setSpacing(10)

        toolbar_card = QFrame()
        toolbar_card.setObjectName("PanelCard")
        toolbar = QHBoxLayout(toolbar_card)
        toolbar.setContentsMargins(10, 10, 10, 10)
        toolbar.setSpacing(8)
        self.start_all_btn = QPushButton("全部开始")
        self.start_all_btn.setObjectName("PrimaryButton")
        self.pause_all_btn = QPushButton("全部暂停")
        self.refresh_tg_btn = QPushButton("刷新 TG 任务")
        self.view_tg_btn = QPushButton("查看 TG 记录")
        self.auto_shutdown_checkbox = QCheckBox("本批完成后关机")
        self.cancel_shutdown_btn = QPushButton("取消关机计划")
        self.cancel_shutdown_btn.setEnabled(False)
        self.shutdown_status_label = QLabel("未启用自动关机")
        self.shutdown_status_label.setObjectName("MutedLabel")
        self.start_all_btn.clicked.connect(self._task_manager.start_all)
        self.pause_all_btn.clicked.connect(self._task_manager.pause_all)
        self.refresh_tg_btn.clicked.connect(self.refresh_telegram_request.emit)
        self.view_tg_btn.clicked.connect(self._show_telegram_records)
        self.auto_shutdown_checkbox.toggled.connect(self._on_auto_shutdown_toggled)
        self.cancel_shutdown_btn.clicked.connect(self.auto_shutdown_cancel_request.emit)
        toolbar.addWidget(self.start_all_btn)
        toolbar.addWidget(self.pause_all_btn)
        toolbar.addWidget(self.refresh_tg_btn)
        toolbar.addWidget(self.view_tg_btn)
        toolbar.addSpacing(10)
        toolbar.addWidget(self.auto_shutdown_checkbox)
        toolbar.addWidget(self.cancel_shutdown_btn)
        toolbar.addWidget(self.shutdown_status_label, 1)
        toolbar.addStretch(1)

        self.active_table = QTableWidget(0, 8)
        self.active_table.setAlternatingRowColors(True)
        self.active_table.setHorizontalHeaderLabels(
            ["任务名称", "平台", "清晰度", "进度", "速度", "大小", "状态", "操作"]
        )
        active_header = self.active_table.horizontalHeader()
        active_header.setSectionResizeMode(0, QHeaderView.Fixed)
        for col in (1, 2, 3, 4, 5, 6):
            active_header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        active_header.setSectionResizeMode(7, QHeaderView.Fixed)
        self.active_table.setColumnWidth(0, 280)
        self.active_table.setColumnWidth(7, 245)
        self.active_table.verticalHeader().setDefaultSectionSize(42)
        self.active_table.setWordWrap(False)
        self.active_table.setTextElideMode(Qt.TextElideMode.ElideRight)

        active_layout.addWidget(toolbar_card)
        active_layout.addWidget(self.active_table, 1)

        done_wrap = QWidget()
        done_layout = QVBoxLayout(done_wrap)
        done_layout.setContentsMargins(0, 0, 0, 0)
        done_layout.setSpacing(10)

        done_toolbar_card = QFrame()
        done_toolbar_card.setObjectName("PanelCard")
        done_toolbar = QHBoxLayout(done_toolbar_card)
        done_toolbar.setContentsMargins(10, 10, 10, 10)
        done_toolbar.setSpacing(8)
        done_toolbar.addWidget(QLabel("日期筛选"))
        self.completed_date_edit = QDateEdit(QDate.currentDate())
        self.completed_date_edit.setCalendarPopup(True)
        self.completed_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.completed_date_edit.dateChanged.connect(self._on_completed_date_changed)
        today_btn = QPushButton("今天")
        today_btn.clicked.connect(self._reset_completed_filter_to_today)
        all_btn = QPushButton("全部")
        all_btn.clicked.connect(self._clear_completed_date_filter)
        done_toolbar.addWidget(self.completed_date_edit)
        done_toolbar.addWidget(today_btn)
        done_toolbar.addWidget(all_btn)
        done_toolbar.addStretch(1)

        self.done_table = QTableWidget(0, 7)
        self.done_table.setAlternatingRowColors(True)
        self.done_table.setHorizontalHeaderLabels(["任务名称", "下载时间", "完成时间", "大小", "清晰度", "文件", "操作"])
        done_header = self.done_table.horizontalHeader()
        done_header.setSectionResizeMode(0, QHeaderView.Fixed)
        done_header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        done_header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        done_header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        done_header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        done_header.setSectionResizeMode(5, QHeaderView.Stretch)
        done_header.setSectionResizeMode(6, QHeaderView.Fixed)
        self.done_table.setColumnWidth(0, 280)
        self.done_table.setColumnWidth(6, 290)
        self.done_table.verticalHeader().setDefaultSectionSize(42)
        self.done_table.setWordWrap(False)
        self.done_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        done_layout.addWidget(done_toolbar_card)
        done_layout.addWidget(self.done_table)

        self.tabs.addTab(active_wrap, "下载中")
        self.tabs.addTab(done_wrap, "已完成")
        root.addWidget(self.tabs, 1)

    def _bind_signals(self) -> None:
        self._task_manager.task_added.connect(self._queue_task_update)
        self._task_manager.task_updated.connect(self._queue_task_update)
        self._task_manager.task_completed.connect(self._queue_task_completed)

    def reload(self) -> None:
        self._pending_active_updates.clear()
        self._pending_completed_reload = False
        self._reload_active()
        self._reload_completed()

    def _reload_active(self) -> None:
        tasks = self._task_manager.active_tasks()
        self.active_table.setRowCount(0)
        self._active_row_map.clear()
        for task in tasks:
            row = self.active_table.rowCount()
            self.active_table.insertRow(row)
            self._fill_active_row(row, task, is_new=True)

    def _reload_completed(self) -> None:
        date_prefix = self._completed_filter_date.toString("yyyy-MM-dd") if self._completed_filter_enabled else ""
        items = self._task_db.list_completed_payloads(date_prefix=date_prefix, limit=1000)
        if not items:
            fallback_items = self._task_manager.completed_tasks()
            items = [item for item in fallback_items if self._matches_completed_date(item)]
        self.done_table.setRowCount(0)
        for row, item in enumerate(items):
            self.done_table.insertRow(row)
            task_name = str(item.get("task_name") or item["video"]["title"])
            title_item = QTableWidgetItem(task_name)
            title_item.setToolTip(task_name)
            self.done_table.setItem(row, 0, title_item)
            self.done_table.setItem(row, 1, QTableWidgetItem(item.get("created_at", "")))
            self.done_table.setItem(row, 2, QTableWidgetItem(item.get("completed_at") or "-"))
            self.done_table.setItem(row, 3, QTableWidgetItem(item["progress"].get("total_text", "-")))
            self.done_table.setItem(row, 4, QTableWidgetItem(item["selected_format"]["quality_label"]))
            file_path = item.get("file_path", "")
            file_item = QTableWidgetItem(file_path)
            file_item.setToolTip(file_path)
            self.done_table.setItem(row, 5, file_item)
            self.done_table.setCellWidget(row, 6, self._build_done_actions(item))

    def _queue_task_update(self, task: dict) -> None:
        task_id = str(task.get("task_id") or "")
        if not task_id:
            return
        self._pending_active_updates[task_id] = task
        if str(task.get("status") or "") == TaskStatus.COMPLETED.value:
            self._pending_completed_reload = True
            self._completed_reload_timer.start()
        self._active_update_timer.start()

    def _queue_task_completed(self, _task: dict) -> None:
        self._pending_completed_reload = True
        self._completed_reload_timer.start()

    def _flush_active_updates(self) -> None:
        pending = list(self._pending_active_updates.values())
        self._pending_active_updates.clear()
        for task in pending:
            self._apply_task_update(task)

    def _flush_completed_reload(self) -> None:
        if not self._pending_completed_reload:
            return
        self._pending_completed_reload = False
        self._reload_completed()

    def _apply_task_update(self, task: dict) -> None:
        status = str(task.get("status", ""))
        active_values = {
            TaskStatus.WAITING.value,
            TaskStatus.DOWNLOADING.value,
            TaskStatus.PAUSED.value,
            TaskStatus.FAILED.value,
        }
        tid = str(task.get("task_id") or "")
        if not tid:
            return

        row = self._find_active_row(tid)
        if status in active_values:
            if row < 0:
                row = self.active_table.rowCount()
                self.active_table.insertRow(row)
                self._fill_active_row(row, task, is_new=True)
            else:
                self._fill_active_row(row, task, is_new=False)
        else:
            if row >= 0:
                self._remove_active_row(row)

    def _on_completed_date_changed(self, value: QDate) -> None:
        self._completed_filter_date = value
        self._completed_filter_enabled = True
        self._reload_completed()

    def _reset_completed_filter_to_today(self) -> None:
        self._completed_filter_enabled = True
        self._completed_filter_date = QDate.currentDate()
        self.completed_date_edit.setDate(self._completed_filter_date)
        self._reload_completed()

    def _clear_completed_date_filter(self) -> None:
        self._completed_filter_enabled = False
        self._reload_completed()

    def _find_active_row(self, task_id: str) -> int:
        mapped = self._active_row_map.get(task_id)
        if mapped is not None and 0 <= mapped < self.active_table.rowCount():
            item = self.active_table.item(mapped, 0)
            if item and str(item.data(Qt.ItemDataRole.UserRole) or "") == task_id:
                return mapped
        for row in range(self.active_table.rowCount()):
            item = self.active_table.item(row, 0)
            if item and str(item.data(Qt.ItemDataRole.UserRole) or "") == task_id:
                self._active_row_map[task_id] = row
                return row
        return -1

    def _remove_active_row(self, row: int) -> None:
        title_item = self.active_table.item(row, 0)
        removed_id = str(title_item.data(Qt.ItemDataRole.UserRole) or "") if title_item else ""
        self.active_table.removeRow(row)
        if removed_id:
            self._active_row_map.pop(removed_id, None)
        for task_id, mapped_row in list(self._active_row_map.items()):
            if mapped_row > row:
                self._active_row_map[task_id] = mapped_row - 1

    def _set_text_item(
        self,
        row: int,
        col: int,
        text: str,
        *,
        tooltip: str = "",
        user_role: str = "",
    ) -> None:
        item = self.active_table.item(row, col)
        if item is None:
            item = QTableWidgetItem()
            self.active_table.setItem(row, col, item)
        item.setText(text)
        if tooltip:
            item.setToolTip(tooltip)
        if user_role:
            item.setData(Qt.ItemDataRole.UserRole, user_role)

    def _fill_active_row(self, row: int, task: dict, *, is_new: bool) -> None:
        progress = task.get("progress") or {}
        task_id = str(task.get("task_id") or "")
        self._active_row_map[task_id] = row
        self._set_text_item(
            row,
            0,
            str(task.get("task_name") or task["video"]["title"]),
            tooltip=str(task.get("task_name") or task["video"]["title"]),
            user_role=task_id,
        )
        self._set_text_item(row, 1, str(task["video"]["platform"]))
        self._set_text_item(row, 2, str(task["selected_format"]["quality_label"]))
        self._set_text_item(row, 3, self._format_percent(progress.get("percent", 0)))
        self._set_text_item(row, 4, str(progress.get("speed_text", "-")))
        downloaded_text = str(progress.get("downloaded_text", "-"))
        total_text = str(progress.get("total_text", "-"))
        if total_text in ("-", "", "0 B"):
            size_text = downloaded_text
        else:
            size_text = f"{downloaded_text} / {total_text}"
        self._set_text_item(row, 5, size_text)
        self._set_text_item(row, 6, str(task["status"]))
        if is_new:
            self.active_table.setCellWidget(row, 7, self._build_active_actions(task))

    def _build_active_actions(self, task: dict) -> QWidget:
        wrap = QWidget()
        layout = QHBoxLayout(wrap)
        layout.setContentsMargins(0, 0, 0, 0)
        btn_pause = QPushButton("暂停")
        btn_resume = QPushButton("继续")
        btn_cancel = QPushButton("取消")
        tid = task["task_id"]
        btn_pause.clicked.connect(lambda: self._task_manager.pause_task(tid))
        btn_resume.clicked.connect(lambda: self._task_manager.resume_task(tid))
        btn_cancel.clicked.connect(lambda: self._task_manager.cancel_task(tid))
        layout.addWidget(btn_pause)
        layout.addWidget(btn_resume)
        layout.addWidget(btn_cancel)
        return wrap

    def _build_done_actions(self, task: dict) -> QWidget:
        wrap = QWidget()
        layout = QHBoxLayout(wrap)
        layout.setContentsMargins(0, 0, 0, 0)
        btn_play = QPushButton("播放")
        btn_open = QPushButton("打开位置")
        btn_retry = QPushButton("重新下载")
        btn_play.setMinimumWidth(68)
        btn_open.setMinimumWidth(86)
        btn_retry.setMinimumWidth(98)
        btn_play.clicked.connect(lambda: self._play_file(task.get("file_path", "")))
        btn_open.clicked.connect(lambda: self._open_location(task.get("file_path", "")))
        btn_retry.clicked.connect(lambda: self.redownload_request.emit(task))
        layout.addWidget(btn_play)
        layout.addWidget(btn_open)
        layout.addWidget(btn_retry)
        return wrap

    def _show_telegram_records(self) -> None:
        dialog = TelegramRecordsDialog(self._task_db, self)
        dialog.exec()

    def set_auto_shutdown_state(self, payload: dict) -> None:
        self._syncing_shutdown_controls = True
        try:
            self.auto_shutdown_checkbox.setChecked(bool(payload.get("armed")))
            self.cancel_shutdown_btn.setEnabled(bool(payload.get("armed")) or bool(payload.get("shutdown_pending")))
            self.shutdown_status_label.setText(str(payload.get("status_text") or "未启用自动关机"))
        finally:
            self._syncing_shutdown_controls = False

    def _play_file(self, path: str) -> None:
        if not path or not os.path.exists(path):
            QMessageBox.warning(self, "提示", "文件不存在。")
            return
        os.startfile(path)

    def _open_location(self, path: str) -> None:
        if not path or not os.path.exists(path):
            QMessageBox.warning(self, "提示", "文件不存在。")
            return
        subprocess.run(["explorer", "/select,", os.path.normpath(path)], check=False)

    def _format_percent(self, value: object) -> str:
        try:
            percent = float(value)
        except (TypeError, ValueError):
            return "0.0%"
        if 0.0 < percent <= 1.0:
            percent *= 100.0
        percent = max(0.0, min(100.0, percent))
        return f"{percent:.1f}%"

    def _matches_completed_date(self, item: dict) -> bool:
        if not self._completed_filter_enabled:
            return True
        target = self._completed_filter_date.toString("yyyy-MM-dd")
        value = str(item.get("completed_at") or item.get("created_at") or "").strip()
        return value.startswith(target)

    def _on_auto_shutdown_toggled(self, checked: bool) -> None:
        if self._syncing_shutdown_controls:
            return
        if checked:
            self.auto_shutdown_arm_request.emit()
            return
        self.auto_shutdown_cancel_request.emit()
