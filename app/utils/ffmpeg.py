from __future__ import annotations

import os
import shutil
import sys
import zipfile
from pathlib import Path
from typing import Callable
from urllib.request import urlopen

FFMPEG_RELEASE_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
LOCALAPPDATA = Path(os.getenv("LOCALAPPDATA", str(Path.home())))
INSTALL_ROOT = LOCALAPPDATA / "d_video" / "ffmpeg"
CURRENT_DIR = INSTALL_ROOT / "current"


def bundled_ffmpeg_bin_dir() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None
    base = Path(getattr(sys, "_MEIPASS", ""))
    if not base:
        return None
    candidate = base / "ffmpeg_bin"
    if (candidate / "ffmpeg.exe").exists():
        return candidate
    return None


def ffmpeg_bin_dir() -> Path:
    return CURRENT_DIR / "bin"


def ensure_ffmpeg_in_path_for_process() -> None:
    bundled = bundled_ffmpeg_bin_dir()
    if bundled:
        _prepend_to_process_path(str(bundled))
    local = ffmpeg_bin_dir()
    if local.exists():
        _prepend_to_process_path(str(local))


def is_ffmpeg_available() -> bool:
    return bool(_resolve_real_ffmpeg())


def ffmpeg_executable() -> str:
    return _resolve_real_ffmpeg() or "ffmpeg"


def install_ffmpeg(progress_cb: Callable[[float, str], None] | None = None) -> Path:
    INSTALL_ROOT.mkdir(parents=True, exist_ok=True)
    tmp_dir = INSTALL_ROOT / "tmp"
    extract_dir = tmp_dir / "extract"
    zip_path = tmp_dir / "ffmpeg-release-essentials.zip"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    extract_dir.mkdir(parents=True, exist_ok=True)

    _download_zip(FFMPEG_RELEASE_URL, zip_path, progress_cb)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)

    ffmpeg_root = _find_ffmpeg_root(extract_dir)
    if ffmpeg_root is None:
        raise RuntimeError("FFmpeg 安装失败：解压后未找到 ffmpeg.exe")

    if CURRENT_DIR.exists():
        shutil.rmtree(CURRENT_DIR)
    shutil.copytree(ffmpeg_root, CURRENT_DIR)

    bin_dir = ffmpeg_bin_dir()
    _prepend_to_process_path(str(bin_dir))
    _persist_user_path(str(bin_dir))
    return bin_dir


def _download_zip(
    url: str,
    target: Path,
    progress_cb: Callable[[float, str], None] | None = None,
) -> None:
    with urlopen(url, timeout=60) as response:
        total = int(response.headers.get("Content-Length") or 0)
        downloaded = 0
        chunk_size = 1024 * 256
        with target.open("wb") as file:
            while True:
                chunk = response.read(chunk_size)
                if not chunk:
                    break
                file.write(chunk)
                downloaded += len(chunk)
                if progress_cb:
                    percent = downloaded / total * 100 if total else 0.0
                    progress_cb(percent, "下载 FFmpeg 安装包")


def _find_ffmpeg_root(extract_dir: Path) -> Path | None:
    for candidate in extract_dir.iterdir():
        if candidate.is_dir() and (candidate / "bin" / "ffmpeg.exe").exists():
            return candidate
    return None


def _prepend_to_process_path(path: str) -> None:
    current = os.environ.get("PATH", "")
    paths = current.split(";") if current else []
    if path not in paths:
        os.environ["PATH"] = f"{path};{current}" if current else path


def _persist_user_path(path: str) -> None:
    try:
        import winreg
    except ImportError:
        return
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            "Environment",
            0,
            winreg.KEY_READ | winreg.KEY_SET_VALUE,
        ) as key:
            try:
                current, reg_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current, reg_type = "", winreg.REG_EXPAND_SZ
            current = current or ""
            paths = [p for p in current.split(";") if p]
            if path not in paths:
                paths.append(path)
                winreg.SetValueEx(key, "Path", 0, reg_type, ";".join(paths))
    except OSError:
        return


def _resolve_real_ffmpeg() -> str:
    ensure_ffmpeg_in_path_for_process()
    bundled = bundled_ffmpeg_bin_dir()
    if bundled:
        candidate = bundled / "ffmpeg.exe"
        if candidate.exists():
            return str(candidate)

    local = ffmpeg_bin_dir() / "ffmpeg.exe"
    if local.exists():
        return str(local)

    system = shutil.which("ffmpeg") or ""
    if _is_real_ffmpeg_path(system):
        return system
    return ""


def _is_real_ffmpeg_path(path: str) -> bool:
    raw = str(path or "").strip()
    if not raw:
        return False
    lowered = raw.lower()
    if "\\windowsapps\\" in lowered:
        return False
    return lowered.endswith("ffmpeg.exe") and Path(raw).exists()
