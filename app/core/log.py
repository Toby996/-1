from __future__ import annotations

import logging
from datetime import datetime, timedelta
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from app.core.app_paths import get_logs_dir


RETENTION_DAYS = 7


def setup_logger() -> logging.Logger:
    log_dir = get_logs_dir()
    _cleanup_old_logs(log_dir)
    logger = logging.getLogger("d_video")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)

    file_handler = TimedRotatingFileHandler(
        filename=log_dir / "app.log",
        when="midnight",
        interval=1,
        backupCount=RETENTION_DAYS,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.INFO)
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return logger


def _cleanup_old_logs(log_dir: Path) -> None:
    cutoff = datetime.now() - timedelta(days=RETENTION_DAYS)
    for path in log_dir.glob("app.log*"):
        try:
            mtime = datetime.fromtimestamp(path.stat().st_mtime)
            if mtime < cutoff:
                path.unlink(missing_ok=True)
        except Exception:
            continue
