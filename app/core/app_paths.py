from __future__ import annotations

import os
from pathlib import Path


APP_HOME_ENV = "D_VIDEO_HOME"
DEFAULT_APP_HOME = Path("H:/d_video_data")


def get_app_home_dir() -> Path:
    override = os.getenv(APP_HOME_ENV, "").strip()
    if override:
        candidate = _ensure_dir(Path(override).expanduser())
        if candidate:
            return candidate

    if Path("H:/").exists():
        candidate = _ensure_dir(DEFAULT_APP_HOME)
        if candidate:
            return candidate

    fallback = _ensure_dir(Path.cwd() / "data")
    if fallback:
        return fallback
    return Path.cwd()


def get_data_dir() -> Path:
    path = get_app_home_dir() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_logs_dir() -> Path:
    path = get_app_home_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _ensure_dir(path: Path) -> Path | None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        return path
    except Exception:
        return None
