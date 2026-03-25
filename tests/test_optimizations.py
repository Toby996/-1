import threading
from pathlib import Path

from app.executors.m3u8_executor import M3U8Executor
from app.executors.m3u8_utils import parse_media_playlist
from app.executors.direct_executor import DirectExecutor
from app.executors.ytdlp_executor import YtDlpExecutor
from app.core.models import AppSettings, DownloadTask, TaskProgress, VideoFormat, VideoInfo
from app.utils import ffmpeg as ffmpeg_utils


def test_m3u8_eta_uses_done_segments_average():
    exe = M3U8Executor()
    # downloaded=1000 bytes over done=10 segments -> avg 100 bytes/seg
    # remaining=5 segments, speed=100 bytes/s -> ETA=5s
    assert exe._eta_text(5, 100.0, 1000, 10) == "00:05"


def test_m3u8_worker_count_boosts_for_large_missav_tasks():
    exe = M3U8Executor()
    settings = AppSettings(max_download_threads=8)
    task = DownloadTask(
        task_id="m1",
        video=VideoInfo(
            platform="missav",
            source_url="https://missav.ws/cn/a",
            video_id="a",
            title="sample",
            uploader="u",
        ),
        selected_format=VideoFormat(
            format_id="fmt",
            quality_label="1080p",
            protocol="m3u8",
            raw={"source": "missav"},
        ),
        output_dir=".",
        progress=TaskProgress(),
    )

    assert exe._segment_worker_count(task, settings, total_segments=2400) == 16
    assert exe._segment_worker_count(task, settings, total_segments=3) == 3


def test_parse_media_playlist_key_uri_with_comma():
    content = """#EXTM3U
#EXT-X-KEY:METHOD=AES-128,URI="key,a.bin",IV=0x1
#EXTINF:5.0,
seg-1.ts
"""
    info = parse_media_playlist("https://cdn.example.com/path/index.m3u8", content)
    assert info.key_info is not None
    assert info.key_info.uri == "https://cdn.example.com/path/key,a.bin"


def test_ytdlp_percent_text_parse():
    exe = YtDlpExecutor()
    assert exe._parse_percent_text(" 12.3% of 10MiB ") == 12.3
    assert exe._parse_percent_text("N/A") == 0.0


def test_ytdlp_hook_uses_percent_text_when_total_unknown():
    exe = YtDlpExecutor()
    updates: list[dict] = []
    hook = exe._hook(updates.append, cancel_event=threading.Event(), pause_event=threading.Event())

    hook(
        {
            "status": "downloading",
            "total_bytes": 0,
            "total_bytes_estimate": 0,
            "downloaded_bytes": 0,
            "_percent_str": "42.5%",
            "speed": None,
            "eta": None,
        }
    )
    assert updates
    assert updates[-1]["percent"] == 42.5


def test_direct_executor_response_total_from_content_range():
    class _Resp:
        status_code = 206
        headers = {"Content-Range": "bytes 100-999/1000"}

    exe = DirectExecutor()
    assert exe._response_total(_Resp(), existed=100) == 1000


def test_direct_executor_split_ranges_cover_full_file():
    exe = DirectExecutor()
    ranges = exe._split_ranges(total=10, workers=3)
    assert ranges == [(0, 3), (4, 6), (7, 9)]


def test_direct_executor_should_parallel_needs_range_support(monkeypatch):
    exe = DirectExecutor()
    monkeypatch.setattr(exe, "_supports_range", lambda *_: True)
    assert exe._should_parallel(
        total=20 * 1024 * 1024,
        existed=0,
        max_workers=4,
        url="https://example.com/v.mp4",
        headers={},
    )
    assert not exe._should_parallel(
        total=20 * 1024 * 1024,
        existed=1,
        max_workers=4,
        url="https://example.com/v.mp4",
        headers={},
    )


def test_direct_executor_parallel_worker_count_boosts_large_files():
    exe = DirectExecutor()
    settings = AppSettings(max_download_threads=8)

    assert exe._parallel_worker_count(settings, total=32 * 1024 * 1024) == 4
    assert exe._parallel_worker_count(settings, total=256 * 1024 * 1024) == 6


def test_direct_executor_parallel_worker_count_caps_twitter_host():
    exe = DirectExecutor()
    settings = AppSettings(max_download_threads=12, max_concurrent_tasks=1)

    workers = exe._parallel_worker_count(
        settings,
        total=512 * 1024 * 1024,
        url="https://video.twimg.com/amplify_video/1/vid/avc1/1280x720/a.mp4?tag=21",
    )
    assert workers == 2


def test_direct_executor_part_manifest_match(tmp_path):
    exe = DirectExecutor()
    manifest = tmp_path / "manifest.json"
    ranges = [(0, 3), (4, 7)]
    exe._write_part_manifest(manifest, "https://example.com/v.mp4", 8, ranges)
    assert exe._part_manifest_matches(manifest, "https://example.com/v.mp4", 8, ranges)
    assert not exe._part_manifest_matches(manifest, "https://example.com/v2.mp4", 8, ranges)


def test_direct_executor_prepare_part_sizes_handles_stale_and_oversized(tmp_path):
    exe = DirectExecutor()
    (tmp_path / "999.part").write_bytes(b"stale")
    (tmp_path / "000.part").write_bytes(b"12345")
    ranges = [(0, 3), (4, 7)]
    sizes = exe._prepare_part_sizes(tmp_path, ranges)
    assert sizes == {0: 0, 1: 0}
    assert not (tmp_path / "999.part").exists()


def test_ffmpeg_windowsapps_stub_not_treated_as_real(monkeypatch):
    monkeypatch.setattr(ffmpeg_utils, "bundled_ffmpeg_bin_dir", lambda: None)
    monkeypatch.setattr(ffmpeg_utils, "ffmpeg_bin_dir", lambda: __import__("pathlib").Path(r"C:\missing"))
    monkeypatch.setattr(ffmpeg_utils.shutil, "which", lambda _name: r"C:\Users\me\AppData\Local\Microsoft\WindowsApps\ffmpeg.CMD")
    assert ffmpeg_utils.is_ffmpeg_available() is False


def test_direct_executor_416_uses_existing_complete_file(monkeypatch, tmp_path):
    exe = DirectExecutor()
    target = tmp_path / "done.mp4"
    target.write_bytes(b"x" * 10)
    updates: list[dict] = []

    monkeypatch.setattr(exe, "_probe_total", lambda *_args, **_kwargs: 10)

    result = exe._handle_range_not_satisfiable(
        url="https://example.com/v.mp4",
        target=target,
        headers={},
        current_size=10,
        cancel_event=threading.Event(),
        pause_event=threading.Event(),
        progress_cb=updates.append,
    )

    assert result == str(target)
    assert updates[-1]["percent"] == 100.0
    assert target.exists()


def test_direct_executor_416_restarts_download_when_local_file_invalid(monkeypatch, tmp_path):
    exe = DirectExecutor()
    target = tmp_path / "stale.mp4"
    target.write_bytes(b"x" * 20)
    updates: list[dict] = []
    called: dict[str, object] = {}

    monkeypatch.setattr(exe, "_probe_total", lambda *_args, **_kwargs: 10)

    def fake_download_single_stream(**kwargs):
        called.update(kwargs)
        Path(kwargs["target"]).write_bytes(b"fresh")
        return str(kwargs["target"])

    monkeypatch.setattr(exe, "_download_single_stream", fake_download_single_stream)

    result = exe._handle_range_not_satisfiable(
        url="https://example.com/v.mp4",
        target=target,
        headers={},
        current_size=20,
        cancel_event=threading.Event(),
        pause_event=threading.Event(),
        progress_cb=updates.append,
    )

    assert result == str(target)
    assert called["existed"] == 0
    assert target.read_bytes() == b"fresh"


def test_direct_executor_validate_final_size_mismatch(tmp_path):
    exe = DirectExecutor()
    target = tmp_path / "bad.mp4"
    target.write_bytes(b"x" * 5)

    try:
        exe._validate_final_size(target, 10)
    except RuntimeError as exc:
        assert "文件大小校验不通过" in str(exc)
    else:
        raise AssertionError("expected file size validation to fail")


def test_direct_executor_ensure_disk_space_raises_when_not_enough(monkeypatch, tmp_path):
    exe = DirectExecutor()

    class _Usage:
        free = 100

    monkeypatch.setattr("app.executors.direct_executor.shutil.disk_usage", lambda _path: _Usage())

    try:
        exe._ensure_disk_space(tmp_path, 1024)
    except RuntimeError as exc:
        assert "磁盘空间不足" in str(exc)
    else:
        raise AssertionError("expected disk space validation to fail")


def test_ytdlp_executor_passes_rate_limit(monkeypatch, tmp_path):
    exe = YtDlpExecutor()
    captured: dict[str, object] = {}
    target = tmp_path / "out.mp4"
    target.write_bytes(b"x")

    def fake_extract_download(_url: str, opts: dict) -> dict:
        captured.update(opts)
        return {"ext": "mp4"}

    monkeypatch.setattr(exe, "_extract_download", fake_extract_download)
    monkeypatch.setattr(exe, "_resolve_output_path", lambda *_args, **_kwargs: target)

    settings = AppSettings(download_speed_limit_mode="limit", download_speed_limit_mb=3.0)
    task = DownloadTask(
        task_id="yt1",
        video=VideoInfo(platform="bilibili", source_url="https://www.bilibili.com/video/BV1xx", video_id="BV1xx", title="sample", uploader="u"),
        selected_format=VideoFormat(format_id="best", quality_label="720p"),
        output_dir=str(tmp_path),
        progress=TaskProgress(),
    )

    result = exe.download(task, settings, threading.Event(), threading.Event(), lambda _payload: None)

    assert result == str(target)
    assert captured["ratelimit"] == int(3.0 * 1024 * 1024)
