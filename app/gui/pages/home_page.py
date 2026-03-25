from __future__ import annotations

import threading
from urllib.request import urlopen

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.core.helpers import extract_video_urls
from app.core.models import VideoFormat, VideoInfo
from app.core.parse_worker import ParseWorker
from app.core.parser_manager import ParserManager
from app.core.settings_manager import SettingsManager


class HomePage(QWidget):
    enqueue_request = Signal(object, object, str)
    log = Signal(str)

    def __init__(self, parser_manager: ParserManager, settings_manager: SettingsManager) -> None:
        super().__init__()
        self._parser_manager = parser_manager
        self._settings_manager = settings_manager
        self._parse_thread: QThread | None = None
        self._parse_worker: ParseWorker | None = None
        self._cards: list[VideoCard] = []
        self._last_auto_filled = ""
        self._is_auto_filling = False
        self._build_ui()
        self.input_box.textChanged.connect(self._on_input_changed)
        self._hook_clipboard()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        top_card = QFrame()
        top_card.setObjectName("PanelCard")
        top_layout = QVBoxLayout(top_card)
        top_layout.setContentsMargins(12, 12, 12, 12)
        top_layout.setSpacing(8)

        title = QLabel("链接解析")
        title.setObjectName("SectionTitle")
        self.input_box = QTextEdit()
        self.input_box.setObjectName("LinkInput")
        supported = ", ".join(self._parser_manager.supported_platforms())
        self.input_box.setPlaceholderText(f"输入一个或多个链接（每行一个）\n支持: {supported}")
        self.input_box.setMaximumHeight(110)

        row = QHBoxLayout()
        row.addStretch(1)
        self.parse_btn = QPushButton("开始解析")
        self.parse_btn.setObjectName("PrimaryButton")
        self.parse_btn.setMinimumWidth(120)
        self.parse_btn.clicked.connect(self._start_parse)
        row.addWidget(self.parse_btn)

        self.status_label = QLabel("等待输入链接")
        self.status_label.setObjectName("MutedLabel")
        self.status_label.setWordWrap(True)

        top_layout.addWidget(title)
        top_layout.addWidget(self.input_box)
        top_layout.addLayout(row)
        top_layout.addWidget(self.status_label)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.cards_container = QWidget()
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(10)
        self.cards_layout.addStretch(1)
        self.scroll.setWidget(self.cards_container)

        root.addWidget(top_card)
        root.addWidget(self.scroll, 1)

    def _hook_clipboard(self) -> None:
        cb = QApplication.clipboard()
        cb.dataChanged.connect(self._try_fill_from_clipboard)
        self._try_fill_from_clipboard()

    def _try_fill_from_clipboard(self) -> None:
        clip_text = QApplication.clipboard().text().strip()
        urls = self._extract_urls(clip_text)
        if not urls:
            return

        new_content = "\n".join(urls)
        current = self.input_box.toPlainText().strip()
        if current and current != self._last_auto_filled:
            return
        if current == new_content:
            return

        self._is_auto_filling = True
        self.input_box.setPlainText(new_content)
        self._is_auto_filling = False
        self._last_auto_filled = new_content
        self.status_label.setText("已从剪贴板识别到链接，并自动填充。")

    def _start_parse(self) -> None:
        urls = self._extract_urls(self.input_box.toPlainText())
        if not urls:
            QMessageBox.warning(self, "提示", "请至少输入一个有效链接。")
            return
        self._clear_cards()
        self.status_label.setText(f"开始解析，共 {len(urls)} 个链接...")
        self.parse_btn.setEnabled(False)

        thread = QThread(self)
        worker = ParseWorker(self._parser_manager, self._settings_manager, urls)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.log.connect(self.log.emit)
        worker.item_ok.connect(self._on_parse_ok)
        worker.item_error.connect(self._on_parse_error)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_parse_finished)
        self._parse_thread = thread
        self._parse_worker = worker
        thread.start()

    def _extract_urls(self, content: str) -> list[str]:
        urls = extract_video_urls(content)
        return [url for url in urls if self._parser_manager.can_handle_url(url)]

    def _on_parse_ok(self, payload: dict) -> None:
        info = VideoInfo.from_dict(payload)
        card = VideoCard(info)
        card.download_clicked.connect(self.enqueue_request.emit)
        self._cards.append(card)
        self.cards_layout.insertWidget(self.cards_layout.count() - 1, card)
        self.status_label.setText(f"解析成功: {len(self._cards)} 个视频")

    def _on_parse_error(self, url: str, message: str) -> None:
        self.log.emit(f"解析失败: {url} -> {message}")
        self.status_label.setText("解析中存在失败项，请查看日志。")

    def _on_parse_finished(self) -> None:
        self.parse_btn.setEnabled(True)
        self._parse_thread = None
        self._parse_worker = None
        if not self._cards:
            self.status_label.setText("未解析到可下载视频。")

    def _on_input_changed(self) -> None:
        if self._is_auto_filling:
            return
        text = self.input_box.toPlainText().strip()
        if text != self._last_auto_filled:
            self._last_auto_filled = ""

    def _clear_cards(self) -> None:
        for card in self._cards:
            card.setParent(None)
            card.deleteLater()
        self._cards.clear()


class VideoCard(QFrame):
    download_clicked = Signal(object, object, str)
    thumbnail_loaded = Signal(bytes)

    def __init__(self, info: VideoInfo) -> None:
        super().__init__()
        self.setObjectName("VideoCard")
        self._info = info
        self._cover_label: QLabel | None = None
        self.thumbnail_loaded.connect(self._apply_thumbnail)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(12)

        cover = QLabel("No Cover")
        cover.setFixedSize(170, 96)
        cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cover.setStyleSheet("background:#201c23;border:1px solid #3a3440;border-radius:10px;color:#b8acb5;")
        self._cover_label = cover
        self._load_thumbnail_async(self._info.thumbnail)

        detail = QVBoxLayout()
        detail.setSpacing(6)
        title = QLabel(self._info.title)
        title.setObjectName("SectionTitle")
        title.setWordWrap(True)
        uploader = QLabel(f"作者: {self._info.uploader}")
        uploader.setObjectName("MutedLabel")
        duration = QLabel(f"时长: {int(self._info.duration)} 秒")
        duration.setObjectName("MutedLabel")
        platform = QLabel(f"平台: {self._info.platform}")
        platform.setObjectName("MutedLabel")

        bottom = QHBoxLayout()
        self.name_input = QLineEdit(self._info.title)
        self.name_input.setPlaceholderText("任务名称")
        self.format_combo = QComboBox()
        for fmt in self._info.formats:
            self.format_combo.addItem(fmt.quality_label, fmt.to_dict())
        btn = QPushButton("下载")
        btn.setObjectName("PrimaryButton")
        btn.setMinimumWidth(86)
        btn.clicked.connect(self._on_download)
        bottom.addWidget(self.name_input, 2)
        bottom.addWidget(self.format_combo, 1)
        bottom.addWidget(btn)

        detail.addWidget(title)
        detail.addWidget(uploader)
        detail.addWidget(duration)
        detail.addWidget(platform)
        detail.addLayout(bottom)

        root.addWidget(cover)
        root.addLayout(detail, 1)

    def _load_thumbnail_async(self, url: str) -> None:
        if not url:
            return

        def worker() -> None:
            data = self._fetch_thumbnail_bytes(url)
            if data:
                self.thumbnail_loaded.emit(data)

        threading.Thread(target=worker, daemon=True).start()

    def _fetch_thumbnail_bytes(self, url: str) -> bytes:
        if not url:
            return b""
        try:
            with urlopen(url, timeout=8) as resp:
                return resp.read()
        except Exception:
            return b""

    def _apply_thumbnail(self, data: bytes) -> None:
        if not self._cover_label or not data:
            return
        pix = QPixmap()
        if not pix.loadFromData(data):
            return
        self._cover_label.setPixmap(pix.scaled(170, 96, Qt.AspectRatioMode.KeepAspectRatioByExpanding))

    def _on_download(self) -> None:
        payload = self.format_combo.currentData() or {}
        fmt = VideoFormat.from_dict(payload)
        self.download_clicked.emit(self._info, fmt, self.name_input.text().strip())
