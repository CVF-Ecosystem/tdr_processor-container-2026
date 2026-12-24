"""Desktop contract for an alternative Tk renderer and safe startup."""
import json
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import openpyxl
import pytest

import main
from main import App
from utils.scheduler import TaskScheduler, normalize_time
from utils.desktop_state import DesktopState, Phase
from utils.watcher import Watcher


def test_schedule_normalizes_before_replacing():
    jobs = TaskScheduler(lambda: None)
    jobs.set_schedule(" 8:00 ")
    assert jobs.scheduled_time == "08:00"
    assert normalize_time("23:59") == "23:59"
    for bad in ("8", "24:00", "08:60", "8:0", "08:00:01", None):
        with pytest.raises(ValueError):
            jobs.set_schedule(bad)
        assert jobs.scheduled_time == "08:00"


def test_atomic_settings_failure_preserves_previous(tmp_path, monkeypatch):
    old = tmp_path / "settings.json"
    old.write_text(json.dumps({"schedule_time": "09:00"}))
    monkeypatch.setattr(main, "SETTINGS_FILE", old)
    monkeypatch.setattr(main.os, "replace", Mock(side_effect=PermissionError))
    app = SimpleNamespace(**{name + "_var": Mock(get=lambda: "08:00") for name in
        ("schedule_time", "schedule_enabled", "email_enabled", "recipient_email", "smtp_server", "smtp_port")})
    with pytest.raises(PermissionError):
        App.save_settings(app)
    assert json.loads(old.read_text()) == {"schedule_time": "09:00"}
    assert list(tmp_path.iterdir()) == [old]


def test_mixed_batch_and_old_queue_are_separate():
    state = DesktopState(watching=True).begin("watch")
    after = state.finish(dict(processed_count=1, review_count=9,
        reports=[dict(filename="demo.xlsx", vessel="Demo", voyage="01S", report_id="id")],
        skipped_details=[dict(filename="other.xlsx", reason="Thiếu giờ"),
                         dict(filename="copy.xlsx", duplicate_of="demo.xlsx")]))
    assert state.phase == Phase.IMPORTING and after.phase == Phase.REVIEW
    assert after.reports[0].voyage == "01S" and after.reports[0].report_id == "id"
    assert after.review_total == 9 and len(after.issues) == after.unchanged == 1
    assert after.watching
    retry = state.finish(dict(processed_count=1, export_failed=True, retryable_export=True), retrying=True)
    assert retry.phase == Phase.WAIT_EXCEL and retry.retrying and retry.processed == 0
    assert state.finish({"processed_count": 1}).phase == Phase.IMPORTED
    assert state.finish({"review_count": 9}).phase == Phase.UNCHANGED
    assert state.finish({"fatal": True}).phase == Phase.ERROR


def test_watch_settled_broken_input_and_recovery(tmp_path, monkeypatch):
    now = [1]
    monkeypatch.setattr("utils.watcher.time.monotonic", lambda: now[0])
    folder = tmp_path / "input"
    w = Watcher(folder)
    w.start()
    assert not w.ready_files() and w.folder_missing
    folder.mkdir()
    bad = folder / "bad.xlsx"
    bad.write_bytes(b"incomplete")
    assert not w.ready_files() and not w.folder_missing
    now[0] += 59
    assert not w.ready_files()
    now[0] += 1
    batch = w.ready_files()
    assert w.incomplete(bad, batch[bad])
    w.mark_dispatched(batch)
    assert not w.ready_files()
    from zipfile import ZipFile
    with ZipFile(bad, "w") as z:
        z.writestr("test", b"ok")
    assert not w.ready_files()
    now[0] += 3
    batch = w.ready_files()
    assert not w.incomplete(bad, batch[bad])


def test_store_recovery_precedes_missing_decision(tmp_path, monkeypatch):
    out = tmp_path / "outputs"
    out.mkdir()
    app = SimpleNamespace(output_dir=tmp_path, desktop_state=DesktopState(), _state_listener=Mock())
    app._publish = lambda s: App._publish(app, s)
    assert App._check_store(app)
    db = out / main.output_store.DATABASE
    db.touch()
    assert App._check_store(app)
    db.unlink()
    assert not App._check_store(app)
    assert app.desktop_state.phase == Phase.MISSING_STORE
    monkeypatch.setattr(main.output_store, "recover_pending", lambda path: db.touch())
    assert App._check_store(app) and app.desktop_state.phase == Phase.READY


def test_rejected_only_is_in_review_queue(tmp_path):
    from utils.corrections import list_issues
    result = []
    app = SimpleNamespace(after=lambda delay, fn, *args: fn(*args),
                          on_processing_complete=result.append, update_status=Mock())
    App.processing_worker(app, [tmp_path / "missing.xlsx"], tmp_path, False)
    assert result[0]["review_count"] == 1
    assert [row["filename"] for row in list_issues(tmp_path / "outputs")] == ["missing.xlsx"]


def test_renderer_receives_formula_notice_without_old_widgets():
    states = []
    app = SimpleNamespace(desktop_state=DesktopState())
    app._publish = lambda s: App._publish(app, s)
    App.bind_desktop_state(app, states.append)
    App._show_formula_notice(app, 3)
    App._show_formula_notice(app, 0)
    assert [bool(s.formula_notice) for s in states] == [False, True, False]
    assert "3 chuyến" in states[1].formula_notice


def test_published_import_is_not_called_failed_when_the_review_list_is_not_updated(tmp_path, monkeypatch):
    """Real import of a made-up report. Only the list read after publication fails."""
    from desktop_ui.main_view import card, history_rows
    from tests.test_batch_accounting import workbook
    from utils import corrections
    from utils.output_store import check_history

    path = tmp_path / "sample.xlsx"
    workbook(path)
    monkeypatch.setattr(corrections, "_issues", Mock(side_effect=PermissionError("Thư mục đang bận")))
    result = []
    app = SimpleNamespace(after=lambda delay, fn, *args: fn(*args), _approval=None,
                          on_processing_complete=result.append, update_status=Mock(), update_progress=Mock())

    def imported():
        App.processing_worker(app, [path], tmp_path, False)
        state = DesktopState(review_total=2).begin("manual").finish(result.pop())
        shown = card(state)
        rows = [(name, text) for _, name, text, _ in history_rows(state, "")]
        assert state.phase == Phase.REVIEW and shown["kind"] == "warn"
        assert "Chưa nhập được" not in shown["title"] and "Chưa nhập" not in [text for _, text in rows]
        assert "Chưa cập nhật được danh sách" in shown["lines"][-1] and shown["lines"][-1] in state.message
        assert state.review_total is None
        return state, shown, rows

    state, shown, rows = imported()
    assert check_history(tmp_path / "outputs")[0] == {path.name}
    assert state.processed == 1 and shown["title"].startswith("Đã nhập 1 báo cáo")
    assert [text for _, text in rows] == ["Đã nhập"]
    # Picking the file again, as the message says, imports nothing twice.
    state, shown, rows = imported()
    assert state.processed == 0 and shown["title"].startswith("Không có báo cáo mới")
    assert [text for _, text in rows] == ["Không đổi"]


def test_rejected_files_stay_listed_when_the_review_list_is_not_updated():
    from desktop_ui.main_view import card

    state = DesktopState().begin("manual").finish(dict(
        review_count=None, review_error="Chưa cập nhật được danh sách cần kiểm tra.",
        skipped_details=[dict(filename="bad.xlsx", reason="Thiếu ATD")]))
    shown = card(state)
    assert shown["title"] == "1 tệp chưa nhập được"
    assert shown["lines"] == ["bad.xlsx: Thiếu ATD", "Chưa cập nhật được danh sách cần kiểm tra."]
    assert not state.begin("manual").review_notice
    # Files missing from the list are not said to be in it.
    many = DesktopState().begin("manual").finish(dict(
        review_count=None, review_error="Chưa cập nhật được danh sách cần kiểm tra.",
        skipped_details=[dict(filename=f"{n}.xlsx", reason="Thiếu ATD") for n in range(3)]))
    assert card(many)["lines"][2] == "và 1 tệp khác chưa nhập được" and "Mở Cần kiểm tra" not in many.message


def test_import_result_is_shown_and_recorded_before_a_store_problem():
    order = []
    app = SimpleNamespace(
        desktop_state=DesktopState().begin("manual"), review_window=Mock(busy=False, issue=None), view=SimpleNamespace(_after_import=None),
        _show_formula_notice=Mock(), show_review_count=Mock(), set_gui_state=Mock(), _ask_dates=Mock(),
        history=SimpleNamespace(record=lambda state: order.append(("recorded", state.phase))),
        _publish=lambda state: order.append(("shown", state.phase)),
        _check_store=lambda: order.append(("checked", None)), _notify_import=Mock(),
    )
    App.on_processing_complete(app, dict(processed_count=1, review_count=1, reports=[dict(filename="a.xlsx")]))
    assert order == [("shown", Phase.IMPORTED), ("recorded", Phase.IMPORTED), ("checked", None)]
    app.review_window.reload_after_import.assert_called_once_with()
    app._notify_import.assert_not_called()

    # Closing was promised for the end of this import: the list is read only if the window survives it.
    app.review_window.reload_after_import.reset_mock()
    app.view._after_import, app.after = Mock(), Mock()
    app._reload_review = lambda: App._reload_review(app)
    App.on_processing_complete(app, dict(processed_count=1, review_count=1))
    app.review_window.reload_after_import.assert_not_called()
    app.after.assert_called_once_with(100, app._reload_review)
    app._reload_review()
    app.review_window.reload_after_import.assert_called_once_with()


def test_card_warns_only_for_the_reports_of_this_import(tmp_path, monkeypatch):
    """Older calls waiting in the store must not turn a clean import amber, nor hide a doubtful one."""
    from desktop_ui.main_view import card
    from tests.test_batch_accounting import workbook
    from tests.test_source_history import crane_report

    monkeypatch.chdir(tmp_path)
    for name in ("old", "clean", "doubtful"):
        (tmp_path / name).mkdir()
    old, clean, doubtful = (tmp_path / name / (name + ".xlsx") for name in ("old", "clean", "doubtful"))
    workbook(old, voyage="07S")  # No crane rows.
    workbook(doubtful, voyage="03S")
    crane_report(clean)

    def imported(*paths):
        result = main.ReportProcessor(output_dir=tmp_path / "outputs").process_tdr_files(
            list(paths), confirm_review=lambda *_: True)
        state = DesktopState().begin("manual").finish(result)
        return result, state, card(state)

    result, state, shown = imported(old)
    assert state.phase == Phase.REVIEW and shown["lines"] == ["SAMPLE · 07S"]

    result, state, shown = imported(clean)
    assert result["data_warnings"] and state.review_total == 1  # The old call is still listed.
    assert state.phase == Phase.IMPORTED and shown["kind"] == "ok" and not shown["buttons"]
    assert state.message == "Đã nhập 1 tệp."

    result, state, shown = imported(old, clean)
    assert state.phase == Phase.UNCHANGED and shown["kind"] == ""

    result, state, shown = imported(doubtful)
    assert state.phase == Phase.REVIEW and shown["title"] == "Đã nhập 1 báo cáo, có số liệu cần đối chiếu"
    assert shown["buttons"] == [("Mở Cần kiểm tra", "open_review")]


def test_card_warns_when_a_crane_or_break_of_this_import_is_doubtful(tmp_path, monkeypatch):
    """These appear in Cần kiểm tra only, not among the store warnings."""
    from tests.test_corrections import data
    from tests.test_source_history import crane_report

    path, root, processor = data(tmp_path, monkeypatch)
    clean = tmp_path / "clean.xlsx"
    crane_report(clean)
    with closing(openpyxl.load_workbook(clean)) as book:
        book.active["E3"] = "02S"
        book.save(clean)
    monkeypatch.setattr("report_processor.history_warnings", lambda root: [])
    result = processor.process_tdr_files([path, clean], confirm_review=lambda *_: True)
    checks = {r["filename"]: r["needs_check"] for r in result["reports"]}
    assert checks == {"sample.xlsx": True, "clean.xlsx": False}
    assert DesktopState().finish(result).phase == Phase.REVIEW


def test_card_warns_when_the_store_warnings_cannot_be_read(tmp_path, monkeypatch):
    from tests.test_source_history import crane_report

    monkeypatch.chdir(tmp_path)
    crane_report(tmp_path / "clean.xlsx")
    monkeypatch.setattr("report_processor.history_warnings", Mock(side_effect=OSError))
    result = main.ReportProcessor(output_dir=tmp_path / "outputs").process_tdr_files(
        [tmp_path / "clean.xlsx"], confirm_review=lambda *_: True)
    assert result["processed_count"] == 1 and DesktopState().finish(result).phase == Phase.REVIEW
    # Nothing new was imported, but the store still could not be verified.
    result = main.ReportProcessor(output_dir=tmp_path / "outputs").process_tdr_files([tmp_path / "clean.xlsx"])
    assert result["processed_count"] == 0 and DesktopState().finish(result).phase == Phase.REVIEW


def test_card_warns_while_another_file_of_the_same_voyage_is_held(tmp_path, monkeypatch):
    from tests.test_source_history import crane_report

    monkeypatch.chdir(tmp_path)
    held, clean = tmp_path / "held.xlsx", tmp_path / "clean.xlsx"
    for path in (held, clean):
        crane_report(path)
    with closing(openpyxl.load_workbook(held)) as book:
        book.active["E6"] = book.active["O5"].value  # Leaves when it arrives.
        book.save(held)

    def imported(path):
        return DesktopState().finish(main.ReportProcessor(output_dir=tmp_path / "outputs").process_tdr_files(
            [path], confirm_review=lambda *_: True))

    assert len(imported(held).issues) == 1
    state = imported(clean)
    assert state.processed == 1 and not state.issues
    assert state.phase == Phase.REVIEW and state.review_total == 1


def test_card_names_the_doubtful_reports_of_a_large_import():
    from desktop_ui.main_view import card

    reports = [dict(filename=f"{n}.xlsx", vessel="DEMO", voyage=f"{n}S", report_id=str(n), needs_check=n > 2)
               for n in range(6)]
    shown = card(DesktopState().finish(dict(processed_count=6, reports=reports)))
    assert shown["title"].startswith("Đã nhập 6 báo cáo")
    assert shown["lines"] == ["DEMO · 3S", "DEMO · 4S", "và 1 báo cáo khác trong Cần kiểm tra"]
