"""New desktop window: what it says for each state, and that it only acts through the given commands."""
from dataclasses import replace
from datetime import datetime

import pytest

from desktop_ui.main_view import card, close_plan, history_rows, next_run_text, report_files
from utils.desktop_state import DesktopState, Phase, Report

ONE = Report("a.xlsx", "DEMO", "01S")
BAD = Report("b.xlsx", reason="Thiếu ATD")


def test_card_names_the_ship_only_for_one_report():
    one = card(DesktopState(Phase.IMPORTED, processed=1, reports=(ONE,)))
    assert one["kind"] == "ok" and one["title"] == "Đã nhập DEMO · 01S"
    many = card(DesktopState(Phase.IMPORTED, processed=5, reports=(ONE,) * 5))
    assert many["title"] == "Đã nhập 5 báo cáo" and many["lines"][-1] == "và 2 báo cáo khác"


def test_card_says_when_earlier_figures_were_replaced():
    result = dict(processed_count=1, replaced_count=1, review_count=0, reports=[dict(filename="a.xlsx", vessel="Ship")])
    for extra in ({}, {"review_error": "Chưa đọc được."}):
        state = DesktopState().begin("manual").finish({**result, **extra})
        assert any("Đã thay số cũ của 1 chuyến" in line for line in card(state)["lines"])
    assert not any("Đã thay" in line for line in card(DesktopState().finish(dict(result, replaced_count=0)))["lines"])


def test_card_never_warns_when_nothing_is_new():
    c = card(DesktopState(Phase.UNCHANGED, unchanged=2))
    assert c["kind"] == "" and c["title"] == "Không có báo cáo mới" and not c["buttons"]


def test_card_review_and_excel_promises():
    c = card(DesktopState(Phase.REVIEW, processed=2, issues=(BAD,)))
    assert c["kind"] == "warn" and "b.xlsx: Thiếu ATD" in c["lines"] and c["buttons"] == [("Mở Cần kiểm tra", "open_review")]
    auto = card(DesktopState(Phase.WAIT_EXCEL, retrying=True), can_cancel=True)
    assert "tự ghi tiếp" in auto["lines"][1] and auto["buttons"] == [("Bỏ lần nhập này", "cancel_retry")]
    # A manual import is not retried by the app yet: never promise it.
    manual = card(DesktopState(Phase.WAIT_EXCEL), can_retry=True)
    assert "tự ghi" not in " ".join(manual["lines"]) and manual["buttons"] == [("Nhập lại", "retry")]
    assert card(DesktopState(Phase.WAIT_EXCEL))["buttons"] == []


def test_card_ready_drop_hint_and_store_message():
    assert "Kéo tệp" in card(DesktopState())["lines"][0]
    assert "Kéo tệp" not in card(DesktopState(), drop=False)["lines"][0]
    assert card(DesktopState(message="Chưa có dữ liệu."))["lines"] == ["Chưa có dữ liệu."]
    assert card(DesktopState(Phase.MISSING_STORE, message="Không thấy kho."))["kind"] == "bad"


def test_close_plan_b7():
    idle, busy = DesktopState(), DesktopState(Phase.IMPORTING)
    assert close_plan(idle, False, True) == "quit"
    assert close_plan(replace(idle, watching=True), False, True) == "hide"
    assert close_plan(idle, True, True) == "hide"
    assert close_plan(replace(idle, watching=True), True, False) == "quit"  # no tray icon: never hide
    assert close_plan(busy, False, False) == "wait"


def test_history_and_next_run():
    rows = history_rows(DesktopState(Phase.REVIEW, reports=(ONE,), issues=(BAD,), unchanged=1), "22/07 09:00")
    assert [r[2] for r in rows] == ["Đã nhập", "Cần kiểm tra", "Không đổi"]
    now = datetime(2026, 7, 22, 9)
    assert next_run_text(datetime(2026, 7, 23, 8), now) == "Giờ hẹn kế tiếp: 08:00 ngày mai"
    assert next_run_text(datetime(2026, 7, 22, 17, 30), now) == "Giờ hẹn kế tiếp: 17:30 hôm nay"
    assert next_run_text(None) == ""


def test_folder_lists_reports_without_excel_temp_files(tmp_path):
    for name in ("b.xlsx", "a.XLS", "~$b.xlsx", "note.txt"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    assert [p.name for p in report_files(tmp_path)] == ["a.XLS", "b.xlsx"]


@pytest.fixture
def window():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    yield root
    root.destroy()


def test_view_acts_only_through_actions(window, tmp_path):
    from desktop_ui import mount

    calls = []
    names = ("start_processing", "open_review", "open_web_dashboard", "open_settings", "toggle_watch", "set_overwrite")
    view = mount(window, {n: (lambda *a, n=n: calls.append((n, *a))) for n in names},
                 clock=lambda: datetime(2026, 7, 22, 9))
    (tmp_path / "a.xlsx").write_bytes(b"x")
    view.take([tmp_path])
    assert calls == [("start_processing", [tmp_path / "a.xlsx"])]
    view.take([tmp_path / "note.txt"])
    assert view._prompt == "Chỉ nhận tệp Excel .xlsx hoặc .xls." and len(calls) == 1

    view.render(DesktopState(review_total=3).begin("manual"))
    assert not view.pick.enabled and not view.review.enabled and not view.sw_watch.enabled
    done = []
    assert view.request_close(False, False, lambda: done.append("hide"), lambda: done.append("quit")) == "wait"
    view.render(view.state.finish(dict(processed_count=1, reports=[dict(filename="a.xlsx", vessel="DEMO", voyage="01S")])))
    window.update()
    assert done == ["quit"] and view.history[0] == ("22/07 09:00", "DEMO · 01S", "Đã nhập", "ok")
    assert view.pick.enabled and view.review._text == "Cần kiểm tra (3)" and view.review.kind == "warn"
    view.render(replace(view.state, dashboard_notice="Web Dashboard đang chạy."))
    assert len(view.history) == 1  # a notice is not a new import
    view.sw_watch.invoke()
    assert calls[-1] == ("toggle_watch", True) and not view.sw_watch.on  # shown only when the state says so


def test_settings_keeps_save_in_view(window):
    import tkinter as tk
    from desktop_ui import open_settings
    from desktop_ui.settings_view import FIELDS

    values = {k: (tk.BooleanVar if k.endswith("enabled") else tk.StringVar)(window) for k in FIELDS}
    saved = []
    box = open_settings(window, values, dict(save=lambda: saved.append(values["schedule_time"].get())))
    values["schedule_time"].set("8:00")
    box.window.geometry("500x260")
    box.window.update()
    foot = box.error.master
    assert foot.winfo_y() + foot.winfo_height() <= box.window.winfo_height()
    box.show_error("Giờ hẹn chưa đúng.")
    box._call("save")
    assert saved == ["8:00"] and box.error["text"] == ""
    box.cancel()
    assert not box.window.winfo_exists()
