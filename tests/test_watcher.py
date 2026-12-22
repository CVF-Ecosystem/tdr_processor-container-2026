from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from main import App
from utils.watcher import Watcher


def write_xlsx(path):
    with ZipFile(path, "w") as workbook:
        workbook.writestr("xl/workbook.xml", "<workbook/>")
    return path


@pytest.fixture
def watch(tmp_path, monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr("utils.watcher.time.monotonic", lambda: clock.now)
    watcher = Watcher(tmp_path)

    def tick(seconds=2.0):
        clock.now += seconds
        return watcher.ready_files()

    return watcher, tick


def test_watch_existing_renamed_and_temp_files(tmp_path, watch):
    watcher, tick = watch
    existing = write_xlsx(tmp_path / "existing.xlsx")
    renamed = tmp_path / "renamed.XLSX"
    download = write_xlsx(tmp_path / "download.part")
    write_xlsx(tmp_path / "~$existing.xlsx")
    (tmp_path / "folder.xlsx").mkdir()

    assert tick() == {}
    watcher.start()
    assert tick() == {}
    download.rename(renamed)
    batch = tick()
    assert list(batch) == [existing]
    watcher.mark_dispatched(batch)
    batch = tick()
    assert list(batch) == [renamed]
    watcher.mark_dispatched(batch)
    assert tick(300) == {}

    watcher.stop()
    watcher.start()
    assert tick() == {}
    assert tick() == {}


def test_watch_incomplete_copy_waits_for_zip_and_new_settle_window(tmp_path, watch):
    watcher, tick = watch
    workbook = tmp_path / "copy.xlsx"
    workbook.write_bytes(b"PK\x03\x04 unfinished workbook")
    watcher.start()
    assert tick() == {}
    assert tick(10) == {}

    write_xlsx(workbook)
    assert tick() == {}
    assert tick(1) == {}
    assert list(tick(1)) == [workbook]


def test_watch_locked_file_retries_without_new_file_event(tmp_path, watch, monkeypatch):
    watcher, tick = watch
    workbook = write_xlsx(tmp_path / "locked.xlsx")
    locked = True
    monkeypatch.setattr("utils.watcher.is_file_locked", lambda path: locked)
    watcher.start()

    assert tick() == {}
    assert tick() == {}
    locked = False
    assert list(tick()) == [workbook]


def test_watch_arrivals_while_busy_are_dispatched_afterwards(tmp_path, watch):
    watcher, tick = watch
    worker = Mock()
    worker.is_alive.return_value = True
    app = SimpleNamespace(
        watcher=watcher,
        processor_thread=worker,
        _watch_in_flight=False,
        start_processing=Mock(return_value=True),
        check_watched_files=Mock(),
        after=Mock(),
    )
    watcher.start()
    arriving = write_xlsx(tmp_path / "arriving.xlsx")
    App.check_watched_files(app)
    app.start_processing.assert_not_called()

    worker.is_alive.return_value = False
    App.check_watched_files(app)
    tick()
    App.check_watched_files(app)
    App.check_watched_files(app)
    app.start_processing.assert_called_once()
    assert app.start_processing.call_args.kwargs["input_files"] == [arriving]
    assert app.after.call_count == 4


def test_watch_append_mode_even_with_overwrite_checked(tmp_path, monkeypatch):
    thread = Mock()
    thread_type = Mock(return_value=thread)
    monkeypatch.setattr("main.threading.Thread", thread_type)
    app = SimpleNamespace(
        processor_thread=None,
        overwrite_var=Mock(),
        output_dir=tmp_path,
        set_gui_state=Mock(),
        processing_worker=Mock(),
    )
    app.overwrite_var.get.return_value = True
    workbook = tmp_path / "existing.xlsx"
    batch = {workbook: (1, 1, 1, 1)}

    assert App.start_processing(app, [workbook], watched_batch=batch)
    assert thread_type.call_args.kwargs["args"][-1] is False
    assert thread_type.call_args.kwargs["kwargs"] == {"watched_batch": batch}
    thread.start.assert_called_once()


@pytest.mark.parametrize("race", ["lock", "version", "parser_permission"])
def test_watch_retries_source_race_without_replaying_completed_batch(
    tmp_path, watch, monkeypatch, race
):
    watcher, tick = watch
    workbook = write_xlsx(tmp_path / "locked-late.xlsx")
    watcher.start()
    tick()
    batch = tick()
    watcher.mark_dispatched(batch)

    processor = Mock()
    processor_type = Mock(return_value=processor)
    monkeypatch.setattr("main.ReportProcessor", processor_type)
    monkeypatch.setattr("main.is_file_locked", lambda path: race == "lock")
    if race == "parser_permission":
        processor.process_tdr_files.return_value = {
            "skipped_details": [{"filename": workbook.name, "retryable": True}],
        }
    elif race == "version":
        with ZipFile(workbook, "a") as updated:
            updated.writestr("xl/extra.xml", "<new/>")

    app = SimpleNamespace(
        watcher=watcher,
        _watch_in_flight=True,
        after=lambda _, callback, *args: callback(*args),
        update_status=Mock(),
        update_progress=Mock(),
        on_processing_complete=Mock(),
        set_gui_state=Mock(),
    )
    App.processing_worker(app, [workbook], tmp_path, False, watched_batch=batch)
    app.on_processing_complete.assert_not_called()
    assert not app._watch_in_flight
    assert tick() == {}
    assert list(tick()) == [workbook]


def test_watch_reenable_retries_failed_export_only(tmp_path, watch):
    watcher, tick = watch
    complete = write_xlsx(tmp_path / "complete.xlsx")
    failed = write_xlsx(tmp_path / "export-failed.xlsx")
    watcher.start()
    tick()
    batch = tick()
    assert set(batch) == {complete, failed}
    watcher.mark_dispatched(batch)
    watcher.retry_on_restart({failed: batch[failed]})
    assert tick(300) == {}

    watcher.stop()
    watcher.start()
    assert tick() == {}
    assert list(tick()) == [failed]
