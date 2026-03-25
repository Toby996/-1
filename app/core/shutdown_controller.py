from __future__ import annotations

import subprocess
import sys
from typing import Callable

from PySide6.QtCore import QObject, Signal

from app.core.log import setup_logger
from app.core.task_manager import TaskManager


class ShutdownController(QObject):
    state_changed = Signal(dict)
    message = Signal(str)

    def __init__(
        self,
        task_manager: TaskManager,
        *,
        shutdown_delay_seconds: int = 60,
        command_runner: Callable[[list[str]], None] | None = None,
    ) -> None:
        super().__init__()
        self._logger = setup_logger()
        self._task_manager = task_manager
        self._shutdown_delay_seconds = max(0, int(shutdown_delay_seconds))
        self._command_runner = command_runner or self._run_command
        self._armed = False
        self._shutdown_pending = False
        self._status_text = "未启用自动关机"
        self._task_status_cache: dict[str, str] = {}
        self._last_queue_snapshot: tuple[int, int] | None = None

        self._task_manager.task_added.connect(self._on_task_added)
        self._task_manager.task_updated.connect(self._on_task_updated)
        self._task_manager.task_completed.connect(self._on_task_completed)

    def state(self) -> dict:
        return {
            "armed": self._armed,
            "shutdown_pending": self._shutdown_pending,
            "status_text": self._status_text,
        }

    def arm(self) -> tuple[bool, str]:
        self._abort_shutdown_if_needed()
        self._task_status_cache = {
            str(item.get("task_id") or ""): str(item.get("status") or "")
            for item in self._task_manager.active_tasks()
            if str(item.get("task_id") or "")
        }
        self._last_queue_snapshot = None
        self._set_state(
            armed=True,
            shutdown_pending=False,
            status_text="已启用自动关机，将在无等待/下载中任务时自动关机。",
        )
        self._evaluate_queue_status()
        return True, self._status_text

    def cancel(self, reason: str = "已取消自动关机计划。") -> None:
        self._abort_shutdown_if_needed()
        self._task_status_cache.clear()
        self._last_queue_snapshot = None
        self._set_state(
            armed=False,
            shutdown_pending=False,
            status_text=reason,
        )

    def prepare_for_exit(self) -> None:
        self._abort_shutdown_if_needed()

    def _on_task_added(self, task: dict) -> None:
        if not self._armed:
            return
        self._remember_task_status(task)
        self._evaluate_queue_status()

    def _on_task_updated(self, task: dict) -> None:
        if not self._armed:
            return
        if not self._remember_task_status(task) and not self._shutdown_pending:
            return
        self._evaluate_queue_status()

    def _on_task_completed(self, task: dict) -> None:
        if not self._armed:
            return
        self._remember_task_status(task)
        self._evaluate_queue_status()

    def _remember_task_status(self, task: dict) -> bool:
        task_id = str(task.get("task_id") or "")
        if not task_id:
            return False
        status = str(task.get("status") or "")
        previous = self._task_status_cache.get(task_id)
        self._task_status_cache[task_id] = status
        return previous != status

    def _evaluate_queue_status(self) -> None:
        if not self._armed:
            return
        waiting_count = 0
        downloading_count = 0
        for item in self._task_manager.active_tasks():
            status = str(item.get("status") or "")
            if status == "等待":
                waiting_count += 1
            elif status == "下载中":
                downloading_count += 1

        snapshot = (waiting_count, downloading_count)
        if waiting_count > 0 or downloading_count > 0:
            if self._shutdown_pending:
                self._abort_shutdown_if_needed()
                self._set_state(
                    armed=True,
                    shutdown_pending=False,
                    status_text=f"检测到进行中任务（等待 {waiting_count}，下载中 {downloading_count}），继续下载。",
                )
                self._last_queue_snapshot = snapshot
                return
            if snapshot != self._last_queue_snapshot:
                self._set_state(
                    armed=True,
                    shutdown_pending=False,
                    status_text=f"自动关机监控中：等待 {waiting_count}，下载中 {downloading_count}",
                )
                self._last_queue_snapshot = snapshot
            return

        self._last_queue_snapshot = snapshot
        self._trigger_shutdown_if_allowed()

    def _trigger_shutdown_if_allowed(self) -> None:
        if self._shutdown_pending:
            return
        if not sys.platform.startswith("win"):
            self.cancel("当前系统不支持自动关机。")
            return
        try:
            self._command_runner(
                [
                    "shutdown",
                    "/s",
                    "/t",
                    str(self._shutdown_delay_seconds),
                    "/c",
                    "多平台视频下载器任务已完成，准备自动关机。",
                ]
            )
        except Exception as exc:
            self.cancel(f"自动关机执行失败：{exc}")
            return
        self._set_state(
            armed=True,
            shutdown_pending=True,
            status_text=f"当前无等待/下载中任务，系统将在 {self._shutdown_delay_seconds} 秒后自动关机。",
        )

    def _abort_shutdown_if_needed(self) -> None:
        if not self._shutdown_pending or not sys.platform.startswith("win"):
            return
        try:
            self._command_runner(["shutdown", "/a"])
        except Exception:
            self._logger.exception("Abort system shutdown failed")

    def _set_state(
        self,
        *,
        armed: bool,
        shutdown_pending: bool,
        status_text: str,
    ) -> None:
        if (
            self._armed == armed
            and self._shutdown_pending == shutdown_pending
            and self._status_text == status_text
        ):
            return
        self._armed = armed
        self._shutdown_pending = shutdown_pending
        self._status_text = status_text
        self._logger.info("Auto shutdown state: %s", self.state())
        self.state_changed.emit(self.state())
        self.message.emit(status_text)

    def _run_command(self, command: list[str]) -> None:
        subprocess.run(command, check=True, capture_output=True, text=True)
