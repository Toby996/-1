from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any


def _filtered_dataclass_kwargs(payload: dict[str, Any], template: dict[str, Any]) -> dict[str, Any]:
    output = dict(template)
    for key, value in (payload or {}).items():
        if key in output:
            output[key] = value
    return output

class TaskStatus(str, Enum):
    WAITING = "等待"
    DOWNLOADING = "下载中"
    PAUSED = "暂停"
    FAILED = "失败"
    COMPLETED = "已完成"
    CANCELED = "已取消"


@dataclass
class VideoFormat:
    format_id: str
    quality_label: str
    ext: str = "mp4"
    has_audio: bool = True
    width: int = 0
    height: int = 0
    fps: int = 0
    protocol: str = ""
    url: str = ""
    note: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "VideoFormat":
        data = cls(
            format_id=str(payload.get("format_id") or ""),
            quality_label=str(payload.get("quality_label") or ""),
            ext=str(payload.get("ext") or "mp4"),
            has_audio=bool(payload.get("has_audio", True)),
            width=int(payload.get("width") or 0),
            height=int(payload.get("height") or 0),
            fps=int(payload.get("fps") or 0),
            protocol=str(payload.get("protocol") or ""),
            url=str(payload.get("url") or ""),
            note=str(payload.get("note") or ""),
            raw=dict(payload.get("raw") or {}),
        )
        return data


@dataclass
class VideoInfo:
    platform: str
    source_url: str
    video_id: str
    title: str
    uploader: str = "unknown"
    duration: float = 0.0
    thumbnail: str = ""
    formats: list[VideoFormat] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["formats"] = [x.to_dict() for x in self.formats]
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "VideoInfo":
        formats = [VideoFormat.from_dict(x) for x in payload.get("formats", [])]
        return cls(
            platform=str(payload.get("platform") or ""),
            source_url=str(payload.get("source_url") or ""),
            video_id=str(payload.get("video_id") or ""),
            title=str(payload.get("title") or ""),
            uploader=str(payload.get("uploader") or "unknown"),
            duration=float(payload.get("duration") or 0.0),
            thumbnail=str(payload.get("thumbnail") or ""),
            formats=formats,
            extra=dict(payload.get("extra") or {}),
        )


@dataclass
class TaskProgress:
    percent: float = 0.0
    speed_text: str = "-"
    eta_text: str = "-"
    downloaded_text: str = "0 B"
    total_text: str = "-"
    status_text: str = ""

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "TaskProgress":
        return cls(
            percent=float(payload.get("percent") or 0.0),
            speed_text=str(payload.get("speed_text") or "-"),
            eta_text=str(payload.get("eta_text") or "-"),
            downloaded_text=str(payload.get("downloaded_text") or "0 B"),
            total_text=str(payload.get("total_text") or "-"),
            status_text=str(payload.get("status_text") or ""),
        )


@dataclass
class DownloadTask:
    task_id: str
    video: VideoInfo
    selected_format: VideoFormat
    output_dir: str
    source: str = "gui"
    task_name: str = ""
    status: TaskStatus = TaskStatus.WAITING
    progress: TaskProgress = field(default_factory=TaskProgress)
    retries_done: int = 0
    max_retries: int = 3
    error_message: str = ""
    file_path: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    completed_at: str = ""

    def file_name(self) -> str:
        return Path(self.file_path).name if self.file_path else ""

    def unique_key(self) -> str:
        task_name = self.task_name or self.video.title or "video"
        return f"{self.video.platform}:{self.video.video_id}:{self.selected_format.format_id}:{task_name}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "video": self.video.to_dict(),
            "selected_format": self.selected_format.to_dict(),
            "output_dir": self.output_dir,
            "source": self.source,
            "task_name": self.task_name or self.video.title,
            "status": self.status.value,
            "progress": asdict(self.progress),
            "retries_done": self.retries_done,
            "max_retries": self.max_retries,
            "error_message": self.error_message,
            "file_path": self.file_path,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "DownloadTask":
        status_value = str(payload.get("status") or TaskStatus.WAITING.value)
        try:
            status = TaskStatus(status_value)
        except ValueError:
            status = TaskStatus.WAITING
        return cls(
            task_id=str(payload.get("task_id") or ""),
            video=VideoInfo.from_dict(payload.get("video") or {}),
            selected_format=VideoFormat.from_dict(payload.get("selected_format") or {}),
            output_dir=str(payload.get("output_dir") or ""),
            source=str(payload.get("source") or "gui"),
            task_name=str(payload.get("task_name") or ""),
            status=status,
            progress=TaskProgress.from_dict(payload.get("progress") or {}),
            retries_done=int(payload.get("retries_done") or 0),
            max_retries=int(payload.get("max_retries") or 3),
            error_message=str(payload.get("error_message") or ""),
            file_path=str(payload.get("file_path") or ""),
            created_at=str(payload.get("created_at") or datetime.now().isoformat(timespec="seconds")),
            completed_at=str(payload.get("completed_at") or ""),
        )


@dataclass
class AppSettings:
    download_path: str = str(Path.home() / "Downloads")
    default_quality: str = "自动最佳"
    download_speed_limit_mode: str = "unlimited"
    download_speed_limit_mb: float = 10.0
    max_download_threads: int = 4
    max_concurrent_tasks: int = 2
    retry_times: int = 3
    auto_merge_av: bool = True
    cookies_browser: str = "edge"
    ui_theme: str = "dark"
    schedule_mode: str = "direct"
    schedule_start: str = "00:00"
    schedule_end: str = "23:59"
    telegram_bot_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_allowed_user_id: str = ""
    telegram_poll_interval_minutes: int = 5

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def speed_limit_bytes_per_second(self) -> int:
        if str(self.download_speed_limit_mode or "unlimited") != "limit":
            return 0
        try:
            value = float(self.download_speed_limit_mb or 0.0)
        except (TypeError, ValueError):
            return 0
        if value <= 0:
            return 0
        return int(value * 1024 * 1024)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "AppSettings":
        data = _filtered_dataclass_kwargs(payload or {}, cls().to_dict())
        return cls(**data)
