from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, QTimer, Qt
from PySide6.QtGui import QCloseEvent, QColor, QIcon, QPainter, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from app.core.log import setup_logger
from app.core.clipboard_listener import ClipboardListener
from app.core.models import AppSettings, TaskStatus, VideoFormat, VideoInfo
from app.core.parser_manager import ParserManager
from app.core.settings_manager import SettingsManager
from app.core.shutdown_controller import ShutdownController
from app.core.task_scheduler import TaskScheduler
from app.core.telegram_listener import TelegramListener
from app.core.task_manager import TaskManager
from app.gui.pages.home_page import HomePage
from app.gui.pages.settings_page import SettingsPage
from app.gui.pages.tasks_page import TasksPage
from app.gui.theme import apply_theme, normalize_theme
from app.storage.history_store import HistoryStore
from app.storage.task_database import TaskDatabase
from app.utils.ffmpeg import ensure_ffmpeg_in_path_for_process


class MainWindow(QMainWindow):
    _PAGE_TITLES = ["仪表盘", "任务进度", "应用设置"]

    def __init__(self) -> None:
        super().__init__()
        self._logger = setup_logger()
        ensure_ffmpeg_in_path_for_process()
        self.setWindowTitle("多平台视频下载器")

        self.settings_manager = SettingsManager()
        self._current_theme = normalize_theme(self.settings_manager.settings.ui_theme)
        self._apply_theme(self._current_theme, update_nav=False)

        icon_path = self._resolve_icon_path()
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1220, 780)

        self.parser_manager = ParserManager()
        self.task_db = TaskDatabase()
        self.task_manager = TaskManager(self.settings_manager, history_store=HistoryStore())
        self.task_scheduler = TaskScheduler(self.parser_manager, self.settings_manager, self.task_manager, self.task_db)
        self.clipboard_listener = ClipboardListener(self.task_scheduler)
        self.telegram_listener = TelegramListener(self.settings_manager, self.task_db, self.task_scheduler)
        self.shutdown_controller = ShutdownController(self.task_manager)

        self._build_ui()
        self._bind_events()
        self._task_badge_refresh_timer = QTimer(self)
        self._task_badge_refresh_timer.setSingleShot(True)
        self._task_badge_refresh_timer.setInterval(120)
        self._task_badge_refresh_timer.timeout.connect(self._refresh_task_badge)
        self._schedule_timer = QTimer(self)
        self._schedule_timer.timeout.connect(self.task_manager.tick)
        self._schedule_timer.start(15_000)
        self._task_scan_timer = QTimer(self)
        self._task_scan_timer.timeout.connect(self.task_scheduler.run_once)
        self._task_scan_timer.start(30_000)
        QTimer.singleShot(0, self._bootstrap_runtime)

    def _build_ui(self) -> None:
        app_root = QWidget(self)
        app_root.setObjectName("AppRoot")
        root_layout = QHBoxLayout(app_root)
        root_layout.setContentsMargins(14, 14, 14, 10)
        root_layout.setSpacing(12)

        side_rail = QFrame()
        side_rail.setObjectName("SideRail")
        side_rail.setFixedWidth(96)
        side_layout = QVBoxLayout(side_rail)
        side_layout.setContentsMargins(12, 10, 12, 10)
        side_layout.setSpacing(10)

        app_badge = QLabel("DV")
        app_badge.setObjectName("AppBadge")

        self.nav = QWidget()
        self.nav.setObjectName("SideNav")
        nav_layout = QVBoxLayout(self.nav)
        nav_layout.setContentsMargins(0, 4, 0, 4)
        nav_layout.setSpacing(8)

        self.nav_buttons: list[QPushButton] = []
        self.nav_buttons.append(self._build_nav_button("nav_home.svg", "首页", 0))
        self.nav_buttons.append(self._build_nav_button("nav_tasks.svg", "任务", 1))
        self.nav_buttons.append(self._build_nav_button("nav_settings.svg", "设置", 2))
        for btn in self.nav_buttons:
            nav_layout.addWidget(btn, alignment=Qt.AlignmentFlag.AlignHCenter)
        nav_layout.addStretch(1)

        self.task_badge = QLabel(side_rail)
        self.task_badge.setObjectName("TaskBadge")
        self.task_badge.hide()

        side_layout.addWidget(app_badge)
        side_layout.addWidget(self.nav, 1)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(10)

        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(14, 10, 14, 10)

        self.page_title = QLabel(self._PAGE_TITLES[0])
        self.page_title.setObjectName("PageTitle")
        top_hint = QLabel("任务会写入 SQLite，重启后自动恢复")
        top_hint.setObjectName("TopHint")
        top_layout.addWidget(self.page_title)
        top_layout.addStretch(1)
        top_layout.addWidget(top_hint)

        self.stack = QStackedWidget()
        self.home_page = HomePage(self.parser_manager, self.settings_manager)
        self.tasks_page = TasksPage(self.task_manager, self.task_db)
        self.settings_page = SettingsPage(self.settings_manager)
        self.stack.addWidget(self.home_page)
        self.stack.addWidget(self.tasks_page)
        self.stack.addWidget(self.settings_page)
        self._set_nav_index(0)

        content_layout.addWidget(top_bar)
        content_layout.addWidget(self.stack, 1)

        root_layout.addWidget(side_rail)
        root_layout.addWidget(content, 1)
        self.setCentralWidget(app_root)

        self.status = QStatusBar()
        self.setStatusBar(self.status)
        self.status.showMessage("就绪")
        QTimer.singleShot(0, self._refresh_task_badge)

    def _bind_events(self) -> None:
        self.home_page.enqueue_request.connect(self._enqueue_task_from_home)
        self.home_page.log.connect(self._append_log)
        self.tasks_page.redownload_request.connect(self._enqueue_task_from_history)
        self.tasks_page.refresh_telegram_request.connect(self._refresh_telegram_tasks)
        self.tasks_page.auto_shutdown_arm_request.connect(self._arm_auto_shutdown)
        self.tasks_page.auto_shutdown_cancel_request.connect(self._cancel_auto_shutdown)
        self.task_manager.message.connect(self._show_message)
        self.task_manager.task_added.connect(lambda _: self._request_task_badge_refresh())
        self.task_manager.task_updated.connect(lambda _: self._request_task_badge_refresh())
        self.task_manager.task_completed.connect(lambda _: self._request_task_badge_refresh())
        self.settings_manager.changed.connect(self._on_settings_changed)
        self.shutdown_controller.state_changed.connect(self.tasks_page.set_auto_shutdown_state)
        self.shutdown_controller.message.connect(self._show_message)

    def _build_nav_button(self, asset_name: str, tooltip: str, index: int) -> QPushButton:
        btn = QPushButton("")
        btn.setObjectName("SideNavButton")
        btn.setCheckable(True)
        btn.setToolTip(tooltip)
        btn.setFixedSize(58, 58)
        btn.setIconSize(QSize(24, 24))
        btn.setProperty("asset_name", asset_name)
        btn.setIcon(self._load_nav_icon(asset_name))
        btn.clicked.connect(lambda _checked=False, idx=index: self._on_nav_changed(idx))
        return btn

    def _resolve_icon_path(self) -> Path:
        return self._resolve_assets_dir() / "d_video.ico"

    def _resolve_assets_dir(self) -> Path:
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            candidate = Path(sys._MEIPASS) / "app" / "gui" / "assets"
            if candidate.exists():
                return candidate
            # Backward compatible fallback for older pack layouts.
            alt = Path(sys._MEIPASS) / "assets"
            if alt.exists():
                return alt
        exe_assets = Path(sys.executable).resolve().parent / "assets"
        if exe_assets.exists():
            return exe_assets
        return Path(__file__).resolve().parent / "assets"

    def _load_nav_icon(self, name: str) -> QIcon:
        assets = self._resolve_assets_dir()
        path = assets / name
        if not path.exists() and path.suffix.lower() == ".svg":
            alt = assets / f"{path.stem}.png"
            if alt.exists():
                path = alt
        if not path.exists() and path.suffix.lower() == ".png":
            alt = assets / f"{path.stem}.svg"
            if alt.exists():
                path = alt

        pix = QPixmap(str(path))
        if pix.isNull() and path.suffix.lower() == ".svg":
            icon = QIcon(str(path))
            pix = icon.pixmap(64, 64)
        if pix.isNull():
            return QIcon()

        tint = QColor("#ece6ea") if self._current_theme == "dark" else QColor("#2e3a4f")
        tinted = QPixmap(pix.size())
        tinted.fill(Qt.GlobalColor.transparent)
        painter = QPainter(tinted)
        painter.drawPixmap(0, 0, pix)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(tinted.rect(), tint)
        painter.end()
        return QIcon(tinted)

    def _refresh_nav_icons(self) -> None:
        if not hasattr(self, "nav_buttons"):
            return
        for button in self.nav_buttons:
            asset_name = str(button.property("asset_name") or "")
            if asset_name:
                button.setIcon(self._load_nav_icon(asset_name))

    def _apply_theme(self, theme: str, *, update_nav: bool = True) -> None:
        self._current_theme = normalize_theme(theme)
        app = QApplication.instance()
        if app:
            apply_theme(app, self._current_theme)
        if update_nav:
            self._refresh_nav_icons()

    def _on_settings_changed(self, payload: dict) -> None:
        settings = AppSettings.from_dict(payload)
        self._apply_theme(settings.ui_theme)
        self.telegram_listener.apply_settings()
        if settings.telegram_bot_enabled and settings.telegram_bot_token.strip():
            self.telegram_listener.poll_now()

    def _on_nav_changed(self, index: int) -> None:
        self._set_nav_index(index)
        self._refresh_task_badge()

    def _set_nav_index(self, index: int) -> None:
        if not hasattr(self, "stack"):
            return
        if 0 <= index < self.stack.count():
            self.stack.setCurrentIndex(index)
            if index < len(self._PAGE_TITLES):
                self.page_title.setText(self._PAGE_TITLES[index])
        if hasattr(self, "nav_buttons"):
            for i, btn in enumerate(self.nav_buttons):
                btn.blockSignals(True)
                btn.setChecked(i == index)
                btn.blockSignals(False)

    def _enqueue_task_from_home(self, video: VideoInfo, fmt: VideoFormat, task_name: str) -> None:
        self._enqueue(video, fmt, task_name=task_name, allow_duplicate=False)

    def _enqueue_task_from_history(self, payload: dict) -> None:
        video = VideoInfo.from_dict(payload.get("video") or {})
        fmt = VideoFormat.from_dict(payload.get("selected_format") or {})
        self._enqueue(video, fmt, task_name=str(payload.get("task_name") or video.title), allow_duplicate=True)

    def _enqueue(self, video: VideoInfo, fmt: VideoFormat, task_name: str, allow_duplicate: bool) -> None:
        task, is_new = self.task_scheduler.submit_prepared_task(
            video,
            fmt,
            task_name,
            source="gui",
            allow_duplicate=allow_duplicate,
        )
        if not is_new:
            new_name, ok = QInputDialog.getText(
                self,
                "任务重复",
                "检测到任务名称或下载内容重复，请修改任务名称后继续：",
                text=f"{task_name} (2)",
            )
            if ok and new_name.strip():
                self._enqueue(video, fmt, task_name=new_name.strip(), allow_duplicate=False)
                return
            self.status.showMessage("相同任务已存在，已取消创建。", 3000)
            return
        self.status.showMessage(f"任务已加入队列: {task.task_name or video.title}", 3000)
        self._request_task_badge_refresh()

    def _show_message(self, text: str) -> None:
        self.status.showMessage(text, 5000)
        self._append_log(text)

    def _append_log(self, text: str) -> None:
        self._logger.info(text)

    def _refresh_telegram_tasks(self) -> None:
        settings = self.settings_manager.settings
        if not settings.telegram_bot_enabled or not settings.telegram_bot_token.strip():
            self.status.showMessage("Telegram Bot 未启用，无法刷新任务。", 4000)
            return
        self.status.showMessage("正在拉取 Telegram 新任务...", 3000)
        self.telegram_listener.poll_now()
        QTimer.singleShot(1600, self.tasks_page.reload)

    def _refresh_task_badge(self) -> None:
        in_progress = [
            item
            for item in self.task_manager.active_tasks()
            if item.get("status") in (TaskStatus.DOWNLOADING.value, TaskStatus.WAITING.value)
        ]
        count = len(in_progress)
        task_btn = self.nav_buttons[1] if hasattr(self, "nav_buttons") and len(self.nav_buttons) > 1 else None
        if task_btn is None:
            self.task_badge.hide()
            return

        if count <= 0:
            self.task_badge.hide()
            return

        self.task_badge.setText(str(count if count < 100 else "99+"))
        self.task_badge.adjustSize()
        origin = task_btn.mapTo(self.task_badge.parentWidget(), QPoint(0, 0))
        x = max(origin.x() + task_btn.width() - self.task_badge.width() - 5, 2)
        y = max(origin.y() + 5, 2)
        self.task_badge.move(x, y)
        self.task_badge.raise_()
        self.task_badge.show()

    def _request_task_badge_refresh(self) -> None:
        if not hasattr(self, "_task_badge_refresh_timer"):
            return
        self._task_badge_refresh_timer.start()

    def _bootstrap_runtime(self) -> None:
        self.task_scheduler.restore_from_database()
        self.tasks_page.reload()
        self.tasks_page.set_auto_shutdown_state(self.shutdown_controller.state())
        self._request_task_badge_refresh()
        self.telegram_listener.apply_settings()
        if self.settings_manager.settings.telegram_bot_enabled and self.settings_manager.settings.telegram_bot_token.strip():
            self.telegram_listener.poll_now()

    def _arm_auto_shutdown(self) -> None:
        ok, message = self.shutdown_controller.arm()
        if not ok:
            self.status.showMessage(message, 5000)

    def _cancel_auto_shutdown(self) -> None:
        self.shutdown_controller.cancel()

    def activate_from_external_request(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        if sys.platform.startswith("win"):
            self._force_foreground_on_windows()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.shutdown_controller.prepare_for_exit()
        self.task_manager.prepare_for_shutdown()
        event.accept()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._refresh_task_badge()

    def _force_foreground_on_windows(self) -> None:
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
        except Exception:
            return
