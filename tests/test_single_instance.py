import time
import uuid

from PySide6.QtCore import QCoreApplication

from app.utils.single_instance import SingleInstanceController


def _app() -> QCoreApplication:
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


def test_single_instance_notifies_existing_instance():
    app = _app()
    name = f"d_video_test_{uuid.uuid4().hex}"
    received: list[str] = []

    primary = SingleInstanceController(name)
    assert primary.acquire_or_activate_existing() is True
    primary.set_activation_handler(lambda: received.append("activate"))

    secondary = SingleInstanceController(name)
    assert secondary.acquire_or_activate_existing() is False

    deadline = time.time() + 2.0
    while time.time() < deadline and not received:
        app.processEvents()
        time.sleep(0.01)

    assert received == ["activate"]

    secondary.close()
    primary.close()
