import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

from app.core.models import AppSettings, TaskStatus, VideoFormat, VideoInfo
from app.core.parser_manager import ParserManager
from app.core.settings_manager import SettingsManager
from app.core.source_registry import SourceRegistry, SourceSpec, get_source_registry
from app.core.task_manager import TaskManager, _RunningControl
from app.storage.config_store import ConfigStore
from app.storage.history_store import HistoryStore
from app.storage.task_state_store import TaskStateStore


def test_parser_manager_match_platforms():
    mgr = ParserManager()
    assert mgr.match("https://x.com/a/status/123").name == "twitter"
    assert mgr.match("https://www.bilibili.com/video/BV1xx").name == "bilibili"
    assert mgr.match("https://v.douyin.com/abcd/").name == "douyin"
    assert mgr.match("https://missav.ws/cn/snos-059-uncensored-leak").name == "missav"
    assert mgr.match("https://example.com/index.m3u8").name == "m3u8"
    assert mgr.match("https://example.com/abc") is None


def test_source_registry_marker_detection_by_platform_and_link():
    registry = get_source_registry()

    missav_video = VideoInfo(
        platform="missav",
        source_url="https://missav.ws/cn/demo",
        video_id="demo",
        title="demo",
        uploader="u",
        formats=[],
    )
    assert registry.marker_for(missav_video) == "massav"
    assert registry.marker_for(source_url="https://x.com/a/status/1") == "X"
    assert registry.marker_for(source_url="https://t.me/share/url?url=https://x.com/a/status/1") == "TG"
    assert registry.marker_for(source_url="https://www.bilibili.com/video/BV1xx") == ""


def test_source_registry_strip_marker_supports_legacy_and_registered_labels():
    registry = get_source_registry()

    assert registry.strip_marker("【X】name") == "name"
    assert registry.strip_marker("【TG】name") == "name"
    assert registry.strip_marker("【massav】name") == "name"
    assert registry.strip_marker("【MissAV】name") == "name"
    assert registry.strip_marker("plain") == "plain"


def test_parser_manager_supported_platforms_uses_source_registry_order():
    registry = SourceRegistry(
        [
            SourceSpec(key="one", display_name="One", parser_factory=lambda: type("P1", (), {"can_handle": lambda self, _url: False})()),
            SourceSpec(key="two", display_name="Two"),
            SourceSpec(key="three", display_name="Three", parser_factory=lambda: type("P3", (), {"can_handle": lambda self, _url: False})()),
        ]
    )

    mgr = ParserManager(source_registry=registry)
    assert mgr.supported_platforms() == ["One", "Three"]


def test_m3u8_parser_master(monkeypatch):
    from app.parsers import m3u8_parser as module

    master_text = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=1280x720
720/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=400000,RESOLUTION=640x360
360/index.m3u8
"""
    monkeypatch.setattr(module, "fetch_text", lambda _: master_text)
    parser = module.M3U8Parser()
    info = parser.parse("https://example.com/master.m3u8", AppSettings())
    assert info.platform == "m3u8"
    assert len(info.formats) == 2
    assert info.formats[0].url.startswith("https://example.com/")


def test_task_manager_deduplicate(tmp_path):
    cfg = ConfigStore(tmp_path / "settings.json")
    hist = HistoryStore(tmp_path / "history.json")
    state = TaskStateStore(tmp_path / "active_tasks.json")
    settings_mgr = SettingsManager(cfg)
    tm = TaskManager(settings_mgr, hist, state)
    tm._schedule = lambda: None  # avoid starting real download threads in unit test

    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/123",
        video_id="123",
        title="t",
        uploader="u",
        formats=[],
    )
    fmt = VideoFormat(format_id="f1", quality_label="720p")
    _, is_new1 = tm.enqueue(info, fmt, str(tmp_path))
    _, is_new2 = tm.enqueue(info, fmt, str(tmp_path))
    assert is_new1 is True
    assert is_new2 is False


def test_task_manager_uses_m3u8_executor_for_missav_m3u8(monkeypatch, tmp_path):
    from app.executors.exceptions import DownloadCancelled

    called = {"m3u8": 0, "ytdlp": 0}

    class _FakeM3U8Executor:
        def download(self, *_args, **_kwargs):
            called["m3u8"] += 1
            raise DownloadCancelled()

    class _FakeYtDlpExecutor:
        def download(self, *_args, **_kwargs):
            called["ytdlp"] += 1
            return ""

    monkeypatch.setattr("app.core.task_manager.M3U8Executor", _FakeM3U8Executor)
    monkeypatch.setattr("app.core.task_manager.YtDlpExecutor", _FakeYtDlpExecutor)
    monkeypatch.setattr(TaskManager, "_schedule", lambda self: None)

    cfg = ConfigStore(tmp_path / "settings.json")
    hist = HistoryStore(tmp_path / "history.json")
    state = TaskStateStore(tmp_path / "active_tasks.json")
    settings_mgr = SettingsManager(cfg)
    tm = TaskManager(settings_mgr, hist, state)

    info = VideoInfo(
        platform="missav",
        source_url="https://missav.ws/dm14/en/stars-796-uncensored-leak",
        video_id="stars-796-uncensored-leak",
        title="stars-796",
        uploader="MissAV",
        formats=[],
    )
    fmt = VideoFormat(
        format_id="missav-m3u8-1",
        quality_label="720p",
        protocol="m3u8",
        url="https://surrit.com/demo/1280x720/video.m3u8",
        raw={"headers": {"Referer": info.source_url}},
    )
    task, _ = tm.enqueue(info, fmt, str(tmp_path))
    tm._run_task(task.task_id, threading.Event(), threading.Event())

    assert called["m3u8"] == 1
    assert called["ytdlp"] == 0


def test_twitter_parser_fallback(monkeypatch):
    from app.parsers.twitter_parser import TwitterParser

    parser = TwitterParser()

    def fake_super_parse_many(self, url, settings):
        raise RuntimeError("链接中未找到视频。")

    def fake_fallback(url):
        return [
            VideoInfo(
                platform="twitter",
                source_url=url,
                video_id="1",
                title="fallback",
                uploader="twitter",
                formats=[VideoFormat(format_id="tw-direct-1", quality_label="720p", protocol="direct", raw={"source": "savetwitter"})],
            )
        ]

    monkeypatch.setattr(TwitterParser.__mro__[1], "parse_many", fake_super_parse_many)
    monkeypatch.setattr(parser, "_parse_with_fallback", fake_fallback)

    info = parser.parse("https://x.com/a/status/1", AppSettings())
    assert info.title == "fallback"
    assert info.formats[0].protocol == "direct"


def test_twitter_parser_vxtwitter_response(monkeypatch):
    from app.parsers.twitter_parser import TwitterParser

    parser = TwitterParser()

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "tweetID": "203",
                "text": "sample",
                "user_screen_name": "tester",
                "media_extended": [
                    {
                        "type": "video",
                        "url": "https://video.twimg.com/amplify_video/1/vid/avc1/1920x1080/abc.mp4",
                        "duration_millis": 5500,
                        "size": {"width": 1920, "height": 1080},
                        "thumbnail_url": "https://pbs.twimg.com/thumb.jpg",
                    }
                ],
            }

    monkeypatch.setattr("app.parsers.twitter_parser.requests.get", lambda *_, **__: _Resp())

    items = parser._parse_with_vxapi("https://x.com/a/status/203?s=20")
    assert items is not None
    assert len(items) == 1
    info = items[0]
    assert info.video_id == "203"
    assert info.uploader == "tester"
    assert info.duration == 5.5
    assert info.extra.get("source") == "vxtwitter"
    assert info.formats
    assert info.formats[0].quality_label == "1920p"


def test_parser_manager_parse_many_supports_multi_entry(monkeypatch):
    from app.parsers.twitter_parser import TwitterParser

    parser = TwitterParser()

    monkeypatch.setattr(
        parser,
        "_parse_with_fallback",
        lambda _url: [
            VideoInfo(platform="twitter", source_url="u", video_id="1", title="one", uploader="u", formats=[VideoFormat(format_id="a", quality_label="720p")]),
            VideoInfo(platform="twitter", source_url="u", video_id="2", title="two", uploader="u", formats=[VideoFormat(format_id="b", quality_label="720p")]),
        ],
    )
    monkeypatch.setattr(TwitterParser.__mro__[1], "parse_many", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("fail")))

    items = parser.parse_many("https://x.com/a/status/1", AppSettings())
    assert [item.video_id for item in items] == ["1", "2"]


def test_missav_parser_extracts_metadata_and_master_variants(monkeypatch):
    from app.parsers.missav_parser import MissAVParser

    parser = MissAVParser()
    html_text = """
<html>
<head>
  <title>SNOS-059 Uncensored Leak - MISSAV</title>
  <meta property="og:title" content="SNOS-059 Uncensored Leak - MISSAV">
  <meta property="og:image" content="https://img.missav.example/poster.jpg">
  <script type="application/ld+json">
    {"name": "SNOS-059 Uncensored Leak", "thumbnailUrl": "https://img.missav.example/poster.jpg", "duration": "PT1H2M3S"}
  </script>
</head>
<body>
  <script>
    const player = {
      sources: [
        {"label":"Auto","file":"https:\\/\\/cdn.missav.example\\/master.m3u8"}
      ]
    };
  </script>
</body>
</html>
"""
    master_text = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=1920x1080
1080/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=400000,RESOLUTION=1280x720
720/index.m3u8
"""

    monkeypatch.setattr(parser, "_fetch_page", lambda _url, _settings: html_text)
    monkeypatch.setattr(parser, "_fetch_playlist_text", lambda _url, _headers: master_text)

    info = parser.parse("https://missav.ws/cn/snos-059-uncensored-leak", AppSettings())

    assert info.platform == "missav"
    assert info.video_id == "snos-059-uncensored-leak"
    assert info.title == "SNOS-059 Uncensored Leak"
    assert info.thumbnail == "https://img.missav.example/poster.jpg"
    assert info.duration == 3723.0
    assert [fmt.quality_label for fmt in info.formats] == ["1080p", "720p"]
    assert all(fmt.protocol == "m3u8" for fmt in info.formats)
    assert all(fmt.raw.get("headers", {}).get("Referer") == "https://missav.ws/cn/snos-059-uncensored-leak" for fmt in info.formats)


def test_missav_parser_prefers_edge_when_cookie_setting_empty():
    from app.parsers.missav_parser import MissAVParser

    parser = MissAVParser()
    settings = AppSettings(cookies_browser="")
    candidates = parser._ydl_request_candidates(settings)

    assert candidates[0].get("cookiesfrombrowser") == ("edge",)
    assert any(item.get("cookiesfrombrowser") == ("chrome",) for item in candidates)


def test_missav_parser_reports_cookie_copy_error(monkeypatch):
    from app.parsers.missav_parser import MissAVParser

    parser = MissAVParser()
    monkeypatch.setattr(parser, "_ydl_request_candidates", lambda _settings: [])
    monkeypatch.setattr(parser, "_fetch_page_with_browser", lambda _url, _settings: (_ for _ in ()).throw(RuntimeError("browser failed")))
    monkeypatch.setattr(
        "app.parsers.missav_parser.requests.get",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("Could not copy Chrome cookie database")),
    )

    try:
        parser.parse("https://missav.ws/cn/snos-059-uncensored-leak", AppSettings())
    except RuntimeError as exc:
        assert "关闭 Edge/Chrome" in str(exc)
    else:
        raise AssertionError("expected parse to fail")


def test_missav_parser_browser_fallback_recovers_sources(monkeypatch):
    from app.parsers.missav_parser import MissAVParser

    parser = MissAVParser()
    browser_html = """
<html>
<head>
  <meta property="og:title" content="SNOS-059 Browser Fallback - MISSAV">
  <meta property="og:image" content="https://fourhoi.com/snos-059-uncensored-leak/cover-n.jpg">
</head>
<body>
  <script id="__missav_browser_sources__" type="application/json">
    [{"label":"1080p","url":"https://surrit.com/abc/1080p/video.m3u8"},{"label":"720p","url":"https://surrit.com/abc/720p/video.m3u8"}]
  </script>
</body>
</html>
"""

    monkeypatch.setattr(parser, "_fetch_page", lambda _url, _settings: (_ for _ in ()).throw(RuntimeError("blocked")))
    monkeypatch.setattr(parser, "_fetch_page_with_browser", lambda _url, _settings: browser_html)
    monkeypatch.setattr(parser, "_fetch_playlist_text", lambda *_args, **_kwargs: "#EXTM3U\n#EXTINF:2,\nseg.ts\n")

    info = parser.parse("https://missav.ws/cn/snos-059-uncensored-leak", AppSettings())

    assert info.title == "SNOS-059 Browser Fallback"
    assert info.thumbnail == "https://fourhoi.com/snos-059-uncensored-leak/cover-n.jpg"
    assert [fmt.quality_label for fmt in info.formats] == ["1080p", "720p"]
    assert all(fmt.protocol == "m3u8" for fmt in info.formats)


def test_app_settings_ignores_removed_remote_intake_fields():
    payload = {
        "download_path": "D:/video",
        "schedule_mode": "scheduled",
        "remote_intake_enabled": True,
        "remote_intake_host": "0.0.0.0",
        "remote_intake_port": 8787,
        "remote_intake_external_url": "https://example.com",
    }

    settings = AppSettings.from_dict(payload)

    assert settings.download_path == "D:/video"
    assert settings.schedule_mode == "scheduled"


def test_app_settings_ignores_removed_remote_control_fields():
    payload = {
        "download_path": "D:/video",
        "telegram_bot_enabled": True,
        "remote_control_enabled": True,
        "remote_control_host": "0.0.0.0",
        "remote_control_port": 8787,
        "remote_control_external_url": "https://example.com",
    }

    settings = AppSettings.from_dict(payload)

    assert settings.download_path == "D:/video"
    assert settings.telegram_bot_enabled is True
    assert not hasattr(settings, "remote_control_enabled")


def test_app_settings_speed_limit_bytes_per_second():
    settings = AppSettings(download_speed_limit_mode="limit", download_speed_limit_mb=2.5)
    assert settings.speed_limit_bytes_per_second() == int(2.5 * 1024 * 1024)

    unlimited = AppSettings(download_speed_limit_mode="unlimited", download_speed_limit_mb=2.5)
    assert unlimited.speed_limit_bytes_per_second() == 0


def test_history_store_keep_only_recent_7_days(tmp_path):
    history_path = tmp_path / "history.json"
    now = datetime.now()
    recent = (now - timedelta(days=2)).isoformat(timespec="seconds")
    old = (now - timedelta(days=9)).isoformat(timespec="seconds")
    history_path.write_text(
        json.dumps(
            [
                {"task_id": "recent", "created_at": recent, "completed_at": recent},
                {"task_id": "old", "created_at": old, "completed_at": old},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    store = HistoryStore(history_path)
    items = store.load()
    assert [x.get("task_id") for x in items] == ["recent"]

    saved = json.loads(history_path.read_text(encoding="utf-8"))
    assert [x.get("task_id") for x in saved] == ["recent"]


def test_task_manager_restores_active_tasks_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(TaskManager, "_schedule", lambda self: None)
    cfg = ConfigStore(tmp_path / "settings.json")
    hist = HistoryStore(tmp_path / "history.json")
    state = TaskStateStore(tmp_path / "active_tasks.json")

    settings_mgr = SettingsManager(cfg)
    settings = settings_mgr.settings
    settings.download_path = str(tmp_path / "downloads")
    settings_mgr.update(settings)
    tm1 = TaskManager(settings_mgr, hist, state)

    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/123",
        video_id="123",
        title="t",
        uploader="u",
        formats=[],
    )
    fmt = VideoFormat(format_id="f1", quality_label="720p")
    task1, _ = tm1.enqueue(info, fmt, str(tmp_path), task_name="任务一")
    task2, _ = tm1.enqueue(info, fmt, str(tmp_path), task_name="任务二", allow_duplicate=True)

    with tm1._lock:
        tm1._remove_from_queue(task1.task_id)
        tm1._tasks[task1.task_id].status = TaskStatus.DOWNLOADING
        tm1._tasks[task1.task_id].progress.percent = 42.5
        tm1._tasks[task1.task_id].progress.downloaded_text = "42 MB"
        tm1._tasks[task1.task_id].progress.total_text = "100 MB"
        tm1._running[task1.task_id] = _RunningControl(
            thread=threading.Thread(),
            cancel_event=threading.Event(),
            pause_event=threading.Event(),
        )
    tm1._persist_active_state()
    assert tm1.wait_for_persist_idle(3.0) is True

    settings_mgr2 = SettingsManager(cfg)
    tm2 = TaskManager(settings_mgr2, hist, state)
    restored = {item["task_id"]: item for item in tm2.active_tasks()}

    assert task1.task_id in restored
    assert task2.task_id in restored
    assert restored[task1.task_id]["status"] == "等待"
    assert restored[task1.task_id]["progress"]["percent"] == 42.5
    assert restored[task1.task_id]["progress"]["downloaded_text"] == "42 MB"
    assert tm2._queue == [task1.task_id, task2.task_id]


def test_prepare_for_shutdown_keeps_waiting_queue_for_resume(tmp_path, monkeypatch):
    monkeypatch.setattr(TaskManager, "_schedule", lambda self: None)
    cfg = ConfigStore(tmp_path / "settings.json")
    hist = HistoryStore(tmp_path / "history.json")
    state = TaskStateStore(tmp_path / "active_tasks.json")

    settings_mgr = SettingsManager(cfg)
    settings = settings_mgr.settings
    settings.download_path = str(tmp_path / "downloads")
    settings_mgr.update(settings)
    tm = TaskManager(settings_mgr, hist, state)

    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/456",
        video_id="456",
        title="t2",
        uploader="u",
        formats=[],
    )
    fmt = VideoFormat(format_id="f1", quality_label="720p")
    task1, _ = tm.enqueue(info, fmt, str(tmp_path), task_name="继续一")
    task2, _ = tm.enqueue(info, fmt, str(tmp_path), task_name="继续二", allow_duplicate=True)

    with tm._lock:
        tm._remove_from_queue(task1.task_id)
        tm._tasks[task1.task_id].status = TaskStatus.DOWNLOADING
        tm._running[task1.task_id] = _RunningControl(
            thread=threading.Thread(),
            cancel_event=threading.Event(),
            pause_event=threading.Event(),
        )

    tm.prepare_for_shutdown()
    payload = state.load()
    items = {item["task_id"]: item for item in payload["tasks"]}

    assert payload["queue"] == [task2.task_id]
    assert payload["running"] == [task1.task_id]
    assert items[task1.task_id]["status"] == "等待"
    assert items[task2.task_id]["status"] == "等待"


def test_task_manager_recovers_from_part_manifests(tmp_path, monkeypatch):
    monkeypatch.setattr(TaskManager, "_schedule", lambda self: None)
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    cfg = ConfigStore(tmp_path / "settings.json")
    settings_mgr = SettingsManager(cfg)
    settings = settings_mgr.settings
    settings.download_path = str(download_dir)
    settings_mgr.update(settings)

    hist = HistoryStore(tmp_path / "history.json")
    state = TaskStateStore(tmp_path / "active_tasks.json")

    part_dir = download_dir / ".Alice_123456_1280p_parts"
    part_dir.mkdir()
    (part_dir / "manifest.json").write_text(
        json.dumps(
            {
                "url": "https://video.twimg.com/amplify_video/1/vid/avc1/1280x720/video.mp4?tag=21",
                "total": 1000,
                "ranges": [[0, 499], [500, 999]],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (part_dir / "000.part").write_bytes(b"a" * 300)
    (part_dir / "001.part").write_bytes(b"b" * 200)

    tm = TaskManager(settings_mgr, hist, state)
    tasks = tm.active_tasks()

    assert len(tasks) == 1
    restored = tasks[0]
    assert restored["task_name"] == "Alice_123456"
    assert restored["status"] == "等待"
    assert restored["progress"]["downloaded_text"] == "500.0 B"
    assert restored["progress"]["total_text"] == "1000.0 B"
    assert restored["progress"]["percent"] == 50.0
    assert tm._queue == [restored["task_id"]]


def test_task_manager_respects_max_concurrent_tasks(tmp_path, monkeypatch):
    original_schedule = TaskManager._schedule
    monkeypatch.setattr(TaskManager, "_schedule", lambda self: None)

    cfg = ConfigStore(tmp_path / "settings.json")
    hist = HistoryStore(tmp_path / "history.json")
    state = TaskStateStore(tmp_path / "active_tasks.json")
    settings_mgr = SettingsManager(cfg)
    settings = settings_mgr.settings
    settings.max_concurrent_tasks = 2
    settings_mgr.update(settings)
    tm = TaskManager(settings_mgr, hist, state, restore_state=False)

    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/777",
        video_id="777",
        title="t",
        uploader="u",
        formats=[],
    )
    fmt = VideoFormat(format_id="f1", quality_label="720p")
    task1, _ = tm.enqueue(info, fmt, str(tmp_path), task_name="一")
    task2, _ = tm.enqueue(info, fmt, str(tmp_path), task_name="二", allow_duplicate=True)
    task3, _ = tm.enqueue(info, fmt, str(tmp_path), task_name="三", allow_duplicate=True)

    started: list[str] = []

    def fake_start_task(task_id: str) -> None:
        started.append(task_id)

    tm._start_task = fake_start_task  # type: ignore[method-assign]
    original_schedule(tm)

    assert started == [task1.task_id, task2.task_id]
    assert task3.task_id not in started


def test_task_manager_ignores_invalid_temp_state_and_prefers_manifest_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(TaskManager, "_schedule", lambda self: None)
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    cfg = ConfigStore(tmp_path / "settings.json")
    settings_mgr = SettingsManager(cfg)
    settings = settings_mgr.settings
    settings.download_path = str(download_dir)
    settings_mgr.update(settings)

    hist = HistoryStore(tmp_path / "history.json")
    state = TaskStateStore(tmp_path / "active_tasks.json")
    state.save(
        {
            "tasks": [
                {
                    "task_id": "badtask",
                    "video": {
                        "platform": "twitter",
                        "source_url": "https://x.com/a/status/123",
                        "video_id": "123",
                        "title": "t",
                        "uploader": "u",
                        "duration": 0.0,
                        "thumbnail": "",
                        "formats": [],
                        "extra": {},
                    },
                    "selected_format": {
                        "format_id": "f1",
                        "quality_label": "720p",
                        "ext": "mp4",
                        "has_audio": True,
                        "width": 0,
                        "height": 0,
                        "fps": 0,
                        "protocol": "",
                        "url": "",
                        "note": "",
                        "raw": {},
                    },
                    "output_dir": str(tmp_path / "missing-temp"),
                    "task_name": "bad",
                    "status": "下载中",
                    "progress": {
                        "percent": 0.0,
                        "speed_text": "-",
                        "eta_text": "-",
                        "downloaded_text": "0 B",
                        "total_text": "-",
                        "status_text": "下载中",
                    },
                    "retries_done": 0,
                    "max_retries": 3,
                    "error_message": "",
                    "file_path": "",
                    "created_at": "2026-03-12T00:00:00",
                    "completed_at": "",
                }
            ],
            "queue": [],
            "running": ["badtask"],
        }
    )

    part_dir = download_dir / ".Recovered_999999_1280p_parts"
    part_dir.mkdir()
    (part_dir / "manifest.json").write_text(
        json.dumps(
            {
                "url": "https://video.twimg.com/amplify_video/2/vid/avc1/1280x720/video.mp4",
                "total": 100,
                "ranges": [[0, 49], [50, 99]],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (part_dir / "000.part").write_bytes(b"a" * 40)
    (part_dir / "001.part").write_bytes(b"b" * 10)

    tm = TaskManager(settings_mgr, hist, state)
    tasks = tm.active_tasks()

    assert len(tasks) == 1
    assert tasks[0]["task_name"] == "Recovered_999999"
    assert tasks[0]["task_id"] != "badtask"
