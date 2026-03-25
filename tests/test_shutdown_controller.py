from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from app.core.shutdown_controller import ShutdownController


class _FakeTaskManager(QObject):
    task_added = Signal(dict)
    task_updated = Signal(dict)
    task_completed = Signal(dict)

    def __init__(self, active_items: list[dict] | None = None) -> None:
        super().__init__()
        self._active_items = list(active_items or [])

    def active_tasks(self) -> list[dict]:
        return list(self._active_items)

    def set_active_tasks(self, items: list[dict]) -> None:
        self._active_items = list(items)


def test_shutdown_controller_arm_without_queue_triggers_shutdown():
    manager = _FakeTaskManager([])
    commands: list[list[str]] = []
    controller = ShutdownController(manager, command_runner=commands.append)

    ok, message = controller.arm()

    assert ok is True
    assert "无等待/下载中任务" in message
    assert commands
    assert commands[0][:3] == ["shutdown", "/s", "/t"]


def test_shutdown_controller_schedules_shutdown_when_queue_drained():
    manager = _FakeTaskManager(
        [
            {
                "task_id": "task1",
                "status": "下载中",
            }
        ]
    )
    commands: list[list[str]] = []
    controller = ShutdownController(manager, shutdown_delay_seconds=60, command_runner=commands.append)

    ok, _ = controller.arm()
    assert ok is True
    assert commands == []

    manager.set_active_tasks([{"task_id": "task1", "status": "失败"}])
    manager.task_updated.emit({"task_id": "task1", "status": "失败"})

    assert commands
    assert commands[0][:4] == ["shutdown", "/s", "/t", "60"]
    assert controller.state()["shutdown_pending"] is True


def test_shutdown_controller_new_task_aborts_pending_shutdown_and_keeps_armed():
    manager = _FakeTaskManager([])
    commands: list[list[str]] = []
    controller = ShutdownController(manager, shutdown_delay_seconds=30, command_runner=commands.append)

    ok, _ = controller.arm()
    assert ok is True

    manager.set_active_tasks([{"task_id": "task2", "status": "等待"}])
    manager.task_added.emit({"task_id": "task2", "status": "等待"})

    assert commands[0][:4] == ["shutdown", "/s", "/t", "30"]
    assert commands[1] == ["shutdown", "/a"]
    assert controller.state()["armed"] is True
    assert controller.state()["shutdown_pending"] is False


def test_shutdown_controller_pending_queue_does_not_shutdown():
    manager = _FakeTaskManager(
        [
            {
                "task_id": "task1",
                "status": "等待",
            }
        ]
    )
    commands: list[list[str]] = []
    controller = ShutdownController(manager, shutdown_delay_seconds=45, command_runner=commands.append)

    ok, _ = controller.arm()
    assert ok is True

    manager.task_updated.emit({"task_id": "task1", "status": "等待"})
    assert commands == []
    assert controller.state()["shutdown_pending"] is False
