from __future__ import annotations

from PySide6.QtWidgets import QApplication


DARK_QSS = """
QWidget {
    background: #121014;
    color: #e9e4e7;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
}

QToolTip {
    background: #1d1a1f;
    color: #ece7ea;
    border: 1px solid #3a333b;
}

QMainWindow {
    background: #121014;
}

QWidget#AppRoot {
    background: #0f0d12;
}

QFrame#SideRail {
    background: #1b181d;
    border: 1px solid #322d34;
    border-radius: 14px;
}

QLabel#AppBadge {
    min-height: 42px;
    max-height: 42px;
    border-radius: 10px;
    background: #2a2530;
    border: 1px solid #3a3441;
    font-size: 17px;
    font-weight: 700;
    qproperty-alignment: 'AlignCenter';
}

QWidget#SideNav {
    background: transparent;
}
QPushButton#SideNavButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 16px;
    min-height: 56px;
    max-height: 56px;
    min-width: 56px;
    max-width: 56px;
    padding: 0px;
    margin: 0px;
}
QPushButton#SideNavButton:checked {
    background: #373140;
    border: 1px solid #3b3540;
}
QPushButton#SideNavButton:hover:!checked {
    background: #2a252d;
    border: 1px solid #3b3540;
}

QFrame#TopBar {
    background: #171419;
    border: 1px solid #322d34;
    border-radius: 12px;
}

QLabel#PageTitle {
    font-size: 22px;
    font-weight: 700;
    color: #f4eef2;
}

QLabel#TopHint {
    color: #b9afb6;
    font-size: 12px;
}

QLabel#TaskBadge {
    min-width: 18px;
    max-width: 28px;
    min-height: 18px;
    max-height: 18px;
    padding-left: 4px;
    padding-right: 4px;
    border-radius: 9px;
    background: #d44b64;
    color: #fff7fb;
    font-size: 11px;
    font-weight: 700;
    qproperty-alignment: 'AlignCenter';
}

QStatusBar {
    background: #151219;
    border-top: 1px solid #302a32;
    color: #cbc0c8;
}

QFrame#PanelCard, QFrame#VideoCard {
    background: #171419;
    border: 1px solid #302b33;
    border-radius: 16px;
}

QTextEdit, QLineEdit, QComboBox, QSpinBox, QTableWidget, QTabWidget::pane {
    background: #151219;
    border: 1px solid #302a32;
    border-radius: 12px;
}

QTextEdit, QLineEdit {
    padding: 9px;
}

QComboBox, QSpinBox {
    padding: 7px;
    min-height: 20px;
}
QComboBox::drop-down {
    border: none;
    width: 20px;
}

QPushButton {
    background: #2a252d;
    border: 1px solid #3b3540;
    border-radius: 12px;
    color: #eee8eb;
    padding: 7px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background: #373140;
}
QPushButton:pressed {
    background: #433c4f;
}
QPushButton:disabled {
    background: #1e1b21;
    color: #7c747c;
    border-color: #2c2730;
}

QPushButton#PrimaryButton {
    background: #d8c1cb;
    color: #261f27;
    border: 1px solid #e3d2d9;
    font-weight: 600;
}
QPushButton#PrimaryButton:hover {
    background: #e6d2db;
}

QLabel#MutedLabel {
    color: #b6abb3;
}

QLabel#SectionTitle {
    font-size: 14px;
    font-weight: 700;
    color: #f2ecf0;
}

QScrollArea {
    border: none;
    background: transparent;
}
QScrollBar:vertical {
    background: #19161d;
    width: 10px;
    border-radius: 5px;
}
QScrollBar::handle:vertical {
    background: #3a3440;
    border-radius: 5px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QTableWidget {
    gridline-color: #2f2a33;
    selection-background-color: #38323d;
    alternate-background-color: #141118;
}
QHeaderView::section {
    background: #1c1820;
    color: #d7cfd5;
    border: none;
    border-right: 1px solid #2f2b35;
    padding: 8px;
    font-weight: 700;
}

QTabBar::tab {
    background: #19161d;
    border: 1px solid #2f2a33;
    border-bottom: none;
    padding: 7px 14px;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    color: #cfc6ce;
}
QTabBar::tab:selected {
    background: #2d2833;
    color: #eee7eb;
}
"""


LIGHT_QSS = """
QWidget {
    background: #f7f8fb;
    color: #1f2430;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
}

QToolTip {
    background: #ffffff;
    color: #1f2430;
    border: 1px solid #cbd2e0;
}

QMainWindow {
    background: #f7f8fb;
}

QWidget#AppRoot {
    background: #f2f4f8;
}

QFrame#SideRail {
    background: #ffffff;
    border: 1px solid #d5dbe8;
    border-radius: 14px;
}

QLabel#AppBadge {
    min-height: 42px;
    max-height: 42px;
    border-radius: 10px;
    background: #edf2ff;
    border: 1px solid #d4def4;
    font-size: 17px;
    font-weight: 700;
    color: #2b3a55;
    qproperty-alignment: 'AlignCenter';
}

QWidget#SideNav {
    background: transparent;
}
QPushButton#SideNavButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 16px;
    min-height: 56px;
    max-height: 56px;
    min-width: 56px;
    max-width: 56px;
    padding: 0px;
    margin: 0px;
}
QPushButton#SideNavButton:checked {
    background: #e7eefc;
    border: 1px solid #cdd8ee;
}
QPushButton#SideNavButton:hover:!checked {
    background: #f1f5fe;
    border: 1px solid #cdd8ee;
}

QFrame#TopBar {
    background: #ffffff;
    border: 1px solid #d7deea;
    border-radius: 12px;
}

QLabel#PageTitle {
    font-size: 22px;
    font-weight: 700;
    color: #24344f;
}

QLabel#TopHint {
    color: #5d6a7f;
    font-size: 12px;
}

QLabel#TaskBadge {
    min-width: 18px;
    max-width: 28px;
    min-height: 18px;
    max-height: 18px;
    padding-left: 4px;
    padding-right: 4px;
    border-radius: 9px;
    background: #e54861;
    color: #ffffff;
    font-size: 11px;
    font-weight: 700;
    qproperty-alignment: 'AlignCenter';
}

QStatusBar {
    background: #ffffff;
    border-top: 1px solid #d7deea;
    color: #49556a;
}

QFrame#PanelCard, QFrame#VideoCard {
    background: #ffffff;
    border: 1px solid #d7deea;
    border-radius: 16px;
}

QTextEdit, QLineEdit, QComboBox, QSpinBox, QTableWidget, QTabWidget::pane {
    background: #ffffff;
    border: 1px solid #d3dbe8;
    border-radius: 12px;
}

QTextEdit, QLineEdit {
    padding: 9px;
}

QComboBox, QSpinBox {
    padding: 7px;
    min-height: 20px;
}
QComboBox::drop-down {
    border: none;
    width: 20px;
}

QPushButton {
    background: #f1f5fe;
    border: 1px solid #cdd8ee;
    border-radius: 12px;
    color: #24344f;
    padding: 7px 12px;
    font-weight: 600;
}
QPushButton:hover {
    background: #e7eefc;
}
QPushButton:pressed {
    background: #dce7fb;
}
QPushButton:disabled {
    background: #f3f4f6;
    color: #9aa4b6;
    border-color: #e0e4eb;
}

QPushButton#PrimaryButton {
    background: #2f7bff;
    color: #ffffff;
    border: 1px solid #2f7bff;
    font-weight: 600;
}
QPushButton#PrimaryButton:hover {
    background: #2369df;
}

QLabel#MutedLabel {
    color: #6b7689;
}

QLabel#SectionTitle {
    font-size: 14px;
    font-weight: 700;
    color: #24344f;
}

QScrollArea {
    border: none;
    background: transparent;
}
QScrollBar:vertical {
    background: #eff2f7;
    width: 10px;
    border-radius: 5px;
}
QScrollBar::handle:vertical {
    background: #c2ccdb;
    border-radius: 5px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

QTableWidget {
    gridline-color: #d8deea;
    selection-background-color: #dce8ff;
    alternate-background-color: #f8faff;
}
QHeaderView::section {
    background: #eff3fb;
    color: #2b3a55;
    border: none;
    border-right: 1px solid #d8deea;
    padding: 8px;
    font-weight: 700;
}

QTabBar::tab {
    background: #eef2f9;
    border: 1px solid #d7deea;
    border-bottom: none;
    padding: 7px 14px;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    color: #5c6880;
}
QTabBar::tab:selected {
    background: #ffffff;
    color: #24344f;
}
"""


def normalize_theme(theme: str) -> str:
    return "light" if str(theme).lower() == "light" else "dark"


def apply_theme(app: QApplication, theme: str = "dark") -> None:
    current = normalize_theme(theme)
    app.setStyleSheet(LIGHT_QSS if current == "light" else DARK_QSS)
