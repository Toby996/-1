from __future__ import annotations

import re
import uuid
import hashlib
from pathlib import Path

from app.core.models import AppSettings, VideoFormat, VideoInfo
from app.core.source_registry import get_source_registry


def format_bytes(value: int | float | None) -> str:
    if not value:
        return "0 B"
    num = float(value)
    unit = "B"
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            break
        num /= 1024
    return f"{num:.1f} {unit}"


def sanitize_name(text: str) -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|]+", "_", text.strip())
    cleaned = re.sub(r"\s+", "_", cleaned)
    return cleaned[:120] if cleaned else "video"


def link_source_label(video: VideoInfo | None = None, *, source_url: str = "") -> str:
    return get_source_registry().marker_for(video, source_url=source_url)


def strip_source_marker(text: str) -> str:
    return get_source_registry().strip_marker(text)


def decorate_task_name(text: str, source: str, video: VideoInfo | None = None) -> str:
    base = strip_source_marker(text) or "video"
    label = link_source_label(video)
    if not label:
        return base
    return f"【{label}】{base}"


def canonical_task_name(text: str) -> str:
    return sanitize_name(strip_source_marker(text)).casefold()


def make_task_id() -> str:
    return uuid.uuid4().hex[:12]


def make_url_task_id(url: str, *, video_id: str = "", format_id: str = "") -> str:
    raw = f"{url.strip()}|{video_id.strip()}|{format_id.strip()}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def build_output_stem(video: VideoInfo, quality_label: str) -> str:
    author = sanitize_name(video.uploader or "unknown")
    video_id = sanitize_name(video.video_id or "video")
    quality = sanitize_name(quality_label or "best")
    return f"{author}_{video_id}_{quality}"


def build_named_output_stem(task_name: str, quality_label: str) -> str:
    title = sanitize_name(task_name or "video")
    quality = sanitize_name(quality_label or "best")
    return f"{title}_{quality}"


def ensure_dir(path: str) -> str:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return str(target)


_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_TRIM_CHARS = ".,;:!?)]}\"'，。；：！？）】》」』"


def extract_video_urls(content: str) -> list[str]:
    urls: list[str] = []
    for raw in _URL_RE.findall(content or ""):
        url = raw.strip().strip(_TRIM_CHARS)
        if url.startswith(("http://", "https://")):
            urls.append(url)
    dedup: list[str] = []
    seen: set[str] = set()
    for url in urls:
        if url not in seen:
            dedup.append(url)
            seen.add(url)
    return dedup


def pick_default_format(formats: list[VideoFormat], settings: AppSettings) -> VideoFormat:
    if not formats:
        raise RuntimeError("没有可用格式。")
    preference = str(settings.default_quality or "自动最佳")
    if preference == "自动最佳":
        return formats[0]
    for fmt in formats:
        if preference in fmt.quality_label:
            return fmt
    return formats[0]
