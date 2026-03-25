from __future__ import annotations

from PySide6.QtCore import QTime, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from app.core.models import AppSettings
from app.core.settings_manager import SettingsManager


class SettingsPage(QWidget):
    log = Signal(str)

    def __init__(self, settings_manager: SettingsManager) -> None:
        super().__init__()
        self._settings_manager = settings_manager
        self._build_ui()
        self._load(self._settings_manager.settings)
        self._settings_manager.changed.connect(self._on_external_change)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)

        self.path_input = QLineEdit()
        browse_btn = QPushButton("选择")
        browse_btn.clicked.connect(self._browse_path)
        path_wrap = QHBoxLayout()
        path_wrap.setContentsMargins(0, 0, 0, 0)
        path_wrap.addWidget(self.path_input, 1)
        path_wrap.addWidget(browse_btn)

        self.quality_combo = QComboBox()
        for item in ("自动最佳", "1080p", "720p", "480p", "360p"):
            self.quality_combo.addItem(item, item)

        self.cookie_combo = QComboBox()
        for browser in ("edge", "chrome", "firefox", "brave", ""):
            label = "Edge (推荐)" if browser == "edge" else (browser or "不使用")
            self.cookie_combo.addItem(label, browser)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("黑色主题", "dark")
        self.theme_combo.addItem("白色主题", "light")

        download_form = QFormLayout()
        download_form.setHorizontalSpacing(12)
        download_form.setVerticalSpacing(10)
        download_form.addRow("下载路径", path_wrap)
        download_form.addRow("默认清晰度", self.quality_combo)
        download_form.addRow("默认浏览器 Cookie", self.cookie_combo)
        download_form.addRow("界面主题", self.theme_combo)

        self.max_threads_combo = QComboBox()
        for item in (1, 2, 4, 8):
            self.max_threads_combo.addItem(str(item), item)

        self.speed_limit_mode_combo = QComboBox()
        self.speed_limit_mode_combo.addItem("无限制", "unlimited")
        self.speed_limit_mode_combo.addItem("限速", "limit")
        self.speed_limit_value_spin = QDoubleSpinBox()
        self.speed_limit_value_spin.setRange(0.1, 9999.0)
        self.speed_limit_value_spin.setDecimals(1)
        self.speed_limit_value_spin.setSingleStep(0.5)
        self.speed_limit_value_spin.setSuffix(" MB/s")
        self.speed_limit_mode_combo.currentIndexChanged.connect(self._sync_speed_limit_state)
        speed_limit_wrap = QHBoxLayout()
        speed_limit_wrap.setContentsMargins(0, 0, 0, 0)
        speed_limit_wrap.setSpacing(8)
        speed_limit_wrap.addWidget(self.speed_limit_mode_combo)
        speed_limit_wrap.addWidget(self.speed_limit_value_spin)

        self.max_tasks_combo = QComboBox()
        for item in (1, 2, 3, 4, 5, 8):
            self.max_tasks_combo.addItem(str(item), item)

        self.retry_spin = QSpinBox()
        self.retry_spin.setRange(0, 10)
        self.auto_merge_checkbox = QCheckBox("自动合并音视频")

        behavior_form = QFormLayout()
        behavior_form.setHorizontalSpacing(12)
        behavior_form.setVerticalSpacing(10)
        behavior_form.addRow("下载速度限制", speed_limit_wrap)
        behavior_form.addRow("最大下载线程", self.max_threads_combo)
        behavior_form.addRow("最大并行任务数", self.max_tasks_combo)
        behavior_form.addRow("失败重试次数", self.retry_spin)
        behavior_form.addRow("自动合并", self.auto_merge_checkbox)

        self.schedule_mode_combo = QComboBox()
        self.schedule_mode_combo.addItem("直接下载", "direct")
        self.schedule_mode_combo.addItem("定时下载", "scheduled")
        self.schedule_start_edit = QTimeEdit()
        self.schedule_start_edit.setDisplayFormat("HH:mm")
        self.schedule_end_edit = QTimeEdit()
        self.schedule_end_edit.setDisplayFormat("HH:mm")

        scheduler_form = QFormLayout()
        scheduler_form.setHorizontalSpacing(12)
        scheduler_form.setVerticalSpacing(10)
        scheduler_form.addRow("下载时间窗口", self.schedule_mode_combo)
        scheduler_form.addRow("开始时间", self.schedule_start_edit)
        scheduler_form.addRow("结束时间", self.schedule_end_edit)

        self.telegram_enabled_checkbox = QCheckBox("启用 Telegram Bot")
        self.telegram_token_input = QLineEdit()
        self.telegram_token_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.telegram_user_input = QLineEdit()
        self.telegram_poll_spin = QSpinBox()
        self.telegram_poll_spin.setRange(1, 60)

        telegram_form = QFormLayout()
        telegram_form.setHorizontalSpacing(12)
        telegram_form.setVerticalSpacing(10)
        telegram_form.addRow("启用 Telegram Bot", self.telegram_enabled_checkbox)
        telegram_form.addRow("Bot Token", self.telegram_token_input)
        telegram_form.addRow("允许的用户ID", self.telegram_user_input)
        telegram_form.addRow("轮询间隔(分钟)", self.telegram_poll_spin)

        grid.addWidget(self._build_card("下载设置", download_form), 0, 0)
        grid.addWidget(self._build_card("下载行为", behavior_form), 0, 1)
        grid.addWidget(self._build_card("任务调度", scheduler_form), 1, 0)
        grid.addWidget(self._build_card("Telegram Bot", telegram_form), 1, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        save_btn = QPushButton("保存设置")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._save)

        root.addLayout(grid)
        root.addWidget(save_btn, 0)
        root.addStretch(1)

    def _build_card(self, title: str, layout: QFormLayout) -> QWidget:
        card = QFrame()
        card.setObjectName("PanelCard")
        wrapper = QVBoxLayout(card)
        wrapper.setContentsMargins(12, 12, 12, 12)
        wrapper.setSpacing(8)
        header = QPushButton(title)
        header.setFlat(True)
        header.setEnabled(False)
        header.setObjectName("SectionTitle")
        wrapper.addWidget(header)
        wrapper.addLayout(layout)
        return card

    def _browse_path(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "选择下载路径", self.path_input.text())
        if selected:
            self.path_input.setText(selected)

    def _save(self) -> None:
        settings = AppSettings(
            download_path=self.path_input.text().strip(),
            default_quality=str(self.quality_combo.currentData()),
            download_speed_limit_mode=str(self.speed_limit_mode_combo.currentData() or "unlimited"),
            download_speed_limit_mb=float(self.speed_limit_value_spin.value()),
            max_download_threads=int(self.max_threads_combo.currentData()),
            max_concurrent_tasks=int(self.max_tasks_combo.currentData()),
            retry_times=int(self.retry_spin.value()),
            auto_merge_av=self.auto_merge_checkbox.isChecked(),
            cookies_browser=str(self.cookie_combo.currentData() or ""),
            ui_theme=str(self.theme_combo.currentData() or "dark"),
            schedule_mode=str(self.schedule_mode_combo.currentData() or "direct"),
            schedule_start=self.schedule_start_edit.time().toString("HH:mm"),
            schedule_end=self.schedule_end_edit.time().toString("HH:mm"),
            telegram_bot_enabled=self.telegram_enabled_checkbox.isChecked(),
            telegram_bot_token=self.telegram_token_input.text().strip(),
            telegram_allowed_user_id=self.telegram_user_input.text().strip(),
            telegram_poll_interval_minutes=int(self.telegram_poll_spin.value()),
        )
        message = self._validate_settings(settings)
        if message:
            QMessageBox.warning(self, "提示", message)
            return
        self._settings_manager.update(settings)
        QMessageBox.information(self, "提示", "设置已保存。")

    def _load(self, settings: AppSettings) -> None:
        self.path_input.setText(settings.download_path)
        self._set_combo(self.quality_combo, settings.default_quality)
        self._set_combo(self.speed_limit_mode_combo, settings.download_speed_limit_mode or "unlimited")
        self.speed_limit_value_spin.setValue(float(settings.download_speed_limit_mb or 10.0))
        self._set_combo(self.max_threads_combo, settings.max_download_threads)
        self._set_combo(self.max_tasks_combo, settings.max_concurrent_tasks)
        self.retry_spin.setValue(settings.retry_times)
        self.auto_merge_checkbox.setChecked(settings.auto_merge_av)
        self._set_combo(self.cookie_combo, settings.cookies_browser or "edge")
        self._set_combo(self.theme_combo, settings.ui_theme or "dark")
        self._set_combo(self.schedule_mode_combo, settings.schedule_mode or "direct")
        self.schedule_start_edit.setTime(QTime.fromString(settings.schedule_start or "00:00", "HH:mm"))
        self.schedule_end_edit.setTime(QTime.fromString(settings.schedule_end or "23:59", "HH:mm"))
        self.telegram_enabled_checkbox.setChecked(bool(settings.telegram_bot_enabled))
        self.telegram_token_input.setText(settings.telegram_bot_token or "")
        self.telegram_user_input.setText(settings.telegram_allowed_user_id or "")
        self.telegram_poll_spin.setValue(int(settings.telegram_poll_interval_minutes or 5))
        self._sync_speed_limit_state()

    def _set_combo(self, combo: QComboBox, value) -> None:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _on_external_change(self, payload: dict) -> None:
        self._load(AppSettings.from_dict(payload))

    def _validate_settings(self, settings: AppSettings) -> str:
        if not settings.download_path.strip():
            return "下载路径不能为空。"
        if settings.download_speed_limit_mode == "limit" and float(settings.download_speed_limit_mb or 0.0) <= 0:
            return "启用下载限速时，限速值必须大于 0。"
        if settings.schedule_mode == "scheduled" and settings.schedule_start == settings.schedule_end:
            return "定时下载的开始时间和结束时间不能相同。"
        if settings.telegram_bot_enabled:
            if not settings.telegram_bot_token.strip():
                return "启用 Telegram Bot 时，Bot Token 不能为空。"
            if not settings.telegram_allowed_user_id.strip():
                return "启用 Telegram Bot 时，允许的用户 ID 不能为空。"
        return ""

    def _sync_speed_limit_state(self) -> None:
        enabled = str(self.speed_limit_mode_combo.currentData() or "unlimited") == "limit"
        self.speed_limit_value_spin.setEnabled(enabled)
