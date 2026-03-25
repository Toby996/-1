from __future__ import annotations

import sys
import ctypes

from PySide6.QtWidgets import QApplication

from app.core.settings_manager import SettingsManager
from app.gui.main_window import MainWindow
from app.gui.theme import apply_theme
from app.utils.single_instance import SingleInstanceController


def _set_windows_app_id() -> None:
    if not sys.platform.startswith("win"):
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("d_video.app")
    except Exception:
        return


def main() -> int:
    _set_windows_app_id()
    app = QApplication(sys.argv)
    single_instance = SingleInstanceController("d_video_single_instance")
    if not single_instance.acquire_or_activate_existing():
        return 0
    theme = SettingsManager().settings.ui_theme
    apply_theme(app, theme)
    window = MainWindow()
    single_instance.set_activation_handler(window.activate_from_external_request)
    app.aboutToQuit.connect(single_instance.close)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
