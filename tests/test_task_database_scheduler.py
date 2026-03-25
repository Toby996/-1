from pathlib import Path
from datetime import datetime

from app.core.helpers import decorate_task_name, make_url_task_id
from app.core.models import AppSettings, DownloadTask, TaskProgress, TaskStatus, VideoFormat, VideoInfo
from app.core.settings_manager import SettingsManager
from app.core.task_manager import TaskManager
from app.core.task_scheduler import TaskScheduler
from app.storage.config_store import ConfigStore
from app.storage.history_store import HistoryStore
from app.storage.task_database import TaskDatabase
from app.storage.task_state_store import TaskStateStore


class _ParserStub:
    def __init__(self, infos):
        self._infos = infos

    def parse_many(self, _url, _settings):
        return self._infos


def _build_task_manager(tmp_path, monkeypatch):
    monkeypatch.setattr(TaskManager, "_schedule", lambda self: None)
    cfg = ConfigStore(tmp_path / "settings.json")
    hist = HistoryStore(tmp_path / "history.json")
    state = TaskStateStore(tmp_path / "active_tasks.json")
    settings_mgr = SettingsManager(cfg)
    settings = settings_mgr.settings
    settings.download_path = str(tmp_path / "downloads")
    settings_mgr.update(settings)
    manager = TaskManager(settings_mgr, hist, state, restore_state=False)
    return settings_mgr, manager


def test_task_database_roundtrip_prepared_task(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    parser = _ParserStub([])
    scheduler = TaskScheduler(parser, settings_mgr, manager, db)

    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/123",
        video_id="123",
        title="sample",
        uploader="tester",
        formats=[VideoFormat(format_id="fmt1", quality_label="720p", protocol="direct", url="https://cdn.example/video.mp4")],
    )
    fmt = info.formats[0]
    task, created = scheduler.submit_prepared_task(info, fmt, "sample", source="gui")

    assert created is True
    row = db.get_row(task.task_id)
    assert row is not None
    assert row["source"] == "gui"
    assert row["download_created"] == 1
    assert row["task_name"] == decorate_task_name("sample", "gui", info)
    assert manager.has_task(task.task_id) is True


def test_task_scheduler_promotes_raw_url_into_task(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/456",
        video_id="456",
        title="parsed title",
        uploader="tester",
        formats=[VideoFormat(format_id="fmt2", quality_label="1080p", protocol="direct", url="https://cdn.example/456.mp4")],
    )
    scheduler = TaskScheduler(_ParserStub([info]), settings_mgr, manager, db)

    assert scheduler.submit_url("https://x.com/a/status/456", source="telegram") is True
    assert scheduler.wait_for_idle(3.0) is True

    rows = db.list_incomplete_rows()
    assert len(rows) == 1
    row = rows[0]
    assert row["title"] == "parsed title"
    assert row["platform"] == "twitter"
    assert row["source"] == "telegram"
    assert row["download_created"] == 1
    assert row["task_name"] == decorate_task_name("parsed title", "telegram", info)
    assert manager.has_task(row["id"]) is True


def test_task_database_state_value_roundtrip(tmp_path):
    db = TaskDatabase(tmp_path / "tasks.db")
    assert db.get_state_value("telegram_last_update_id", "0") == "0"
    db.set_state_value("telegram_last_update_id", "42")
    assert db.get_state_value("telegram_last_update_id", "0") == "42"


def test_task_database_telegram_event_roundtrip(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/789",
        video_id="789",
        title="telegram title",
        uploader="tester",
        formats=[VideoFormat(format_id="fmt3", quality_label="720p", protocol="direct", url="https://cdn.example/789.mp4")],
    )
    scheduler = TaskScheduler(_ParserStub([info]), settings_mgr, manager, db)
    task, created = scheduler.submit_prepared_task(info, info.formats[0], "telegram title", source="telegram")

    assert created is True

    db.log_telegram_event(
        update_id=101,
        url=info.source_url,
        user_id="12345",
        received_time=1_700_000_000,
        result_status="queued",
        task_id=task.task_id,
        note="已加入任务列表",
    )

    rows = db.list_telegram_events(limit=20)
    assert len(rows) == 1
    row = rows[0]
    assert row["url"] == info.source_url
    assert row["task_id"] == task.task_id
    assert row["task_status"] in ("pending", "downloading")


def test_task_database_telegram_activity_falls_back_to_download_tasks(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/999",
        video_id="999",
        title="history title",
        uploader="tester",
        formats=[VideoFormat(format_id="fmt9", quality_label="720p", protocol="direct", url="https://cdn.example/999.mp4")],
    )
    scheduler = TaskScheduler(_ParserStub([info]), settings_mgr, manager, db)
    task, created = scheduler.submit_prepared_task(info, info.formats[0], "history title", source="telegram")

    assert created is True

    rows = db.list_telegram_activity(limit=20)
    assert len(rows) == 1
    row = rows[0]
    assert row["url"] == info.source_url
    assert row["task_id"] == task.task_id
    assert row["task_name"] == decorate_task_name("history title", "telegram", info)


def test_task_scheduler_async_sync_updates_row_after_task_change(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    parser = _ParserStub([])
    scheduler = TaskScheduler(parser, settings_mgr, manager, db)

    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/321",
        video_id="321",
        title="old name",
        uploader="tester",
        formats=[VideoFormat(format_id="fmt321", quality_label="720p", protocol="direct", url="https://cdn.example/321.mp4")],
    )
    fmt = info.formats[0]
    task, created = scheduler.submit_prepared_task(info, fmt, "old name", source="gui")

    assert created is True

    manager.rename_task(task.task_id, "new name")
    assert scheduler.wait_for_sync_idle(3.0) is True

    row = db.get_row(task.task_id)
    assert row is not None
    assert row["task_name"] == "new name"


def test_task_database_find_task_name_conflict_ignores_source_marker(tmp_path):
    db = TaskDatabase(tmp_path / "tasks.db")
    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/111",
        video_id="111",
        title="done",
        uploader="tester",
        formats=[],
    )
    task = DownloadTask(
        task_id="done_name_conflict",
        video=info,
        selected_format=VideoFormat(format_id="fmt111", quality_label="720p", protocol="direct", url="https://cdn.example/111.mp4"),
        output_dir=str(tmp_path),
        task_name=decorate_task_name("重复名称", "telegram", info),
        status=TaskStatus.COMPLETED,
        progress=TaskProgress(percent=100.0, status_text=TaskStatus.COMPLETED.value),
        file_path=str(tmp_path / "done.mp4"),
        created_at="2026-03-15T10:00:00",
        completed_at="2026-03-15T10:05:00",
    )

    assert db.insert_prepared_task(task, source="telegram", created_time=1742004000, download_created=1) is True

    conflict = db.find_task_name_conflict(decorate_task_name("重复名称", "gui", info))

    assert conflict is not None
    assert conflict["id"] == "done_name_conflict"


def test_task_scheduler_blocks_duplicate_name_against_completed_task(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    parser = _ParserStub([])
    scheduler = TaskScheduler(parser, settings_mgr, manager, db)

    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/222",
        video_id="222",
        title="done",
        uploader="tester",
        formats=[VideoFormat(format_id="fmt222", quality_label="720p", protocol="direct", url="https://cdn.example/222.mp4")],
    )
    done_task = DownloadTask(
        task_id="done222",
        video=info,
        selected_format=info.formats[0],
        output_dir=str(tmp_path),
        task_name=decorate_task_name("已完成同名任务", "telegram", info),
        status=TaskStatus.COMPLETED,
        progress=TaskProgress(percent=100.0, status_text=TaskStatus.COMPLETED.value),
        file_path=str(tmp_path / "done222.mp4"),
        created_at="2026-03-15T10:00:00",
        completed_at="2026-03-15T10:05:00",
        source="telegram",
    )
    assert db.insert_prepared_task(done_task, source="telegram", created_time=1742004000, download_created=1) is True

    task, created = scheduler.submit_prepared_task(info, info.formats[0], "已完成同名任务", source="gui")

    assert created is False
    assert task.task_name == decorate_task_name("已完成同名任务", "gui", info)


def test_task_scheduler_uses_massav_marker_for_missav_links(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    parser = _ParserStub([])
    scheduler = TaskScheduler(parser, settings_mgr, manager, db)

    info = VideoInfo(
        platform="missav",
        source_url="https://missav.ws/cn/snos-059-uncensored-leak",
        video_id="snos-059-uncensored-leak",
        title="sample missav",
        uploader="tester",
        formats=[VideoFormat(format_id="fmtm", quality_label="1080p", protocol="m3u8", url="https://cdn.example/master.m3u8")],
    )

    task, created = scheduler.submit_prepared_task(info, info.formats[0], "sample missav", source="gui")

    assert created is True
    assert task.task_name == "【massav】sample missav"


def test_task_scheduler_allows_same_content_when_name_changed(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    scheduler = TaskScheduler(_ParserStub([]), settings_mgr, manager, db)

    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/333",
        video_id="333",
        title="same video",
        uploader="tester",
        formats=[VideoFormat(format_id="fmt333", quality_label="720p", protocol="direct", url="https://cdn.example/333.mp4")],
    )
    first, created_first = scheduler.submit_prepared_task(info, info.formats[0], "原任务名", source="gui")
    second, created_second = scheduler.submit_prepared_task(info, info.formats[0], "原任务名 (2)", source="gui")

    assert created_first is True
    assert created_second is True
    assert second.task_id != first.task_id
    assert manager.has_task(second.task_id) is True


def test_task_scheduler_submit_url_requeues_failed_task(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    scheduler = TaskScheduler(_ParserStub([]), settings_mgr, manager, db)

    url = "https://x.com/a/status/444"
    task_id = make_url_task_id(url)
    assert db.insert_raw_task(task_id, url, "clipboard", 1742004000) is True
    db.mark_parse_failure(task_id, "fail once")

    recreated = scheduler.submit_url(url, source="clipboard")

    assert recreated is True
    row = db.get_row(task_id)
    assert row is not None
    assert row["status"] == "pending"
    assert int(row["download_created"] or 0) == 0


def test_task_scheduler_leaves_plain_name_for_other_link_types(tmp_path, monkeypatch):
    settings_mgr, manager = _build_task_manager(tmp_path, monkeypatch)
    db = TaskDatabase(tmp_path / "tasks.db")
    parser = _ParserStub([])
    scheduler = TaskScheduler(parser, settings_mgr, manager, db)

    info = VideoInfo(
        platform="bilibili",
        source_url="https://www.bilibili.com/video/BV1xx",
        video_id="BV1xx",
        title="sample bilibili",
        uploader="tester",
        formats=[VideoFormat(format_id="fmtb", quality_label="1080p", protocol="direct", url="https://cdn.example/bv1.mp4")],
    )

    task, created = scheduler.submit_prepared_task(info, info.formats[0], "sample bilibili", source="gui")

    assert created is True
    assert task.task_name == "sample bilibili"


def test_task_database_canceled_status_roundtrip(tmp_path):
    db = TaskDatabase(tmp_path / "tasks.db")
    info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/654",
        video_id="654",
        title="cancel task",
        uploader="tester",
        formats=[],
    )
    task = DownloadTask(
        task_id="cancel001",
        video=info,
        selected_format=VideoFormat(format_id="fmt654", quality_label="720p", protocol="direct", url="https://cdn.example/654.mp4"),
        output_dir=str(tmp_path),
        task_name="cancel task",
        status=TaskStatus.CANCELED,
        progress=TaskProgress(status_text=TaskStatus.CANCELED.value),
        created_at=datetime.now().isoformat(timespec="seconds"),
    )
    inserted = db.insert_prepared_task(task, source="gui", created_time=int(datetime.now().timestamp()), download_created=1)

    assert inserted is True
    row = db.get_row(task.task_id)
    assert row is not None
    assert row["status"] == "canceled"
    restored = db.row_to_task(row)
    assert restored is not None
    assert restored.status == TaskStatus.CANCELED


def test_task_database_completed_payloads_date_filter(tmp_path):
    db = TaskDatabase(tmp_path / "tasks.db")
    base_info = VideoInfo(
        platform="twitter",
        source_url="https://x.com/a/status/888",
        video_id="888",
        title="done",
        uploader="tester",
        formats=[],
    )
    done_today = DownloadTask(
        task_id="done_today",
        video=base_info,
        selected_format=VideoFormat(format_id="fmt888", quality_label="720p", protocol="direct", url="https://cdn.example/888.mp4"),
        output_dir=str(tmp_path),
        task_name="done today",
        status=TaskStatus.COMPLETED,
        progress=TaskProgress(percent=100.0, total_text="1 MB", downloaded_text="1 MB", status_text=TaskStatus.COMPLETED.value),
        file_path=str(tmp_path / "done_today.mp4"),
        created_at="2026-03-13T10:00:00",
        completed_at="2026-03-13T10:05:00",
    )
    done_old = DownloadTask(
        task_id="done_old",
        video=base_info,
        selected_format=VideoFormat(format_id="fmt889", quality_label="480p", protocol="direct", url="https://cdn.example/889.mp4"),
        output_dir=str(tmp_path),
        task_name="done old",
        status=TaskStatus.COMPLETED,
        progress=TaskProgress(percent=100.0, total_text="2 MB", downloaded_text="2 MB", status_text=TaskStatus.COMPLETED.value),
        file_path=str(tmp_path / "done_old.mp4"),
        created_at="2026-03-12T10:00:00",
        completed_at="2026-03-12T10:05:00",
    )

    assert db.insert_prepared_task(done_today, source="gui", created_time=1741821600, download_created=1) is True
    assert db.insert_prepared_task(done_old, source="gui", created_time=1741735200, download_created=1) is True

    items = db.list_completed_payloads(date_prefix="2026-03-13", limit=20)

    assert [item["task_id"] for item in items] == ["done_today"]
