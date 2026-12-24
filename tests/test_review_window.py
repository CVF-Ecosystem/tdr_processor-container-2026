"""Desktop review actions use synthetic records and never launch Excel."""
import time
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils import review_window as review


def new_root():
    """Tk on Windows sometimes fails to start once. Retry so a case is not silently skipped."""
    for _ in range(5):
        try:
            return tk.Tk()
        except tk.TclError as error:
            reason = error
            time.sleep(.2)
    pytest.skip(f"Tk display unavailable: {reason}")


def test_original_only_opens_excel(tmp_path, monkeypatch):
    launch = Mock()
    monkeypatch.setattr(review.os, "startfile", launch, raising=False)
    valid = tmp_path / "form.xlsx"
    invalid = tmp_path / "form.xlsx.exe"
    for source in (valid, invalid):
        source.touch()
    for path in (invalid, "local.xlsx", tmp_path / "missing.xlsx"):
        with pytest.raises(ValueError):
            review.open_source(path)
    review.open_source(valid)
    launch.assert_called_once_with(str(valid))


def test_review_saving_defers_watch_dispatch():
    from main import App
    app = SimpleNamespace(review_window=SimpleNamespace(saving=True), watcher=Mock(),
                          check_watched_files=Mock(), after=Mock(), _watch_in_flight=False,
                          processor_thread=None)
    App.check_watched_files(app)
    app.watcher.ready_files.assert_not_called()
    app.after.assert_called_once_with(2000, app.check_watched_files)


def test_edit_filter_retry_and_export(tmp_path, monkeypatch):
    root = new_root()
    root.withdraw()
    root.show_review_count = Mock()
    root._show_formula_notice = Mock()
    root.processor_thread = None
    root.watcher = SimpleNamespace(path=tmp_path / "watched")
    row = dict(id="x", filename="sample.xlsx", vessel="Ship", voyage="01", reason="Sai giờ",
               path=str(tmp_path / "sample.xlsx"), effect="Chưa tính QC")
    rows = [row, dict(row, reason="Kiểm tra tàu")]
    fields = [dict(key=k, value=v, group="Năng suất", label=k, cell=k)
              for k, v in [("A2", "1"), ("B3", "4")]]
    backend = SimpleNamespace(list_issues=Mock(return_value=rows), edit_fields=Mock(return_value=fields),
                              save_changes=Mock(side_effect=[ValueError("Kiểm tra lại giờ"), "Đã lưu"]),
                              export_issues=Mock(return_value=2))
    error = Mock()
    confirm = Mock(return_value=True)
    monkeypatch.setattr(review.messagebox, "showerror", error)
    monkeypatch.setattr(review.messagebox, "showinfo", Mock())
    monkeypatch.setattr(review.messagebox, "askyesno", confirm)
    callbacks = []
    root.report_callback_exception = lambda *args: callbacks.append(args)
    monkeypatch.setattr(review.filedialog, "asksaveasfilename",
                        Mock(side_effect=[str(root.watcher.path / "a.xlsx"), str(tmp_path / "b.xlsx")]))
    try:
        window = review.ReviewWindow(root, tmp_path / "outputs", backend=backend)
        window.withdraw()

        def wait():
            deadline = time.monotonic() + 10
            while window.busy and time.monotonic() < deadline:
                root.update()
                time.sleep(.005)
            root.update()
            assert not callbacks
            assert not window.busy

        wait()
        root.show_review_count.assert_called_once_with(1)
        assert len(window.table.get_children()) == 2
        window.export()
        wait()
        backend.export_issues.assert_not_called()
        window.export()
        wait()
        backend.export_issues.assert_called_once_with(tmp_path / "outputs", tmp_path / "b.xlsx")
        window.query.set("sai giờ")
        assert len(window.table.get_children()) == 1
        window.activate()
        wait()
        window.value.set("2")
        window.query.set("B3")
        wait()
        window.value.set("7")
        window.undo()
        assert window.changes == {"A2": "2"}
        window.value.set("5")
        window.save()
        wait()
        error.assert_called_with("Kiểm tra báo cáo", "Kiểm tra lại giờ", parent=window)
        assert window.changes == {"A2": "2", "B3": "5"}
        assert "1 → 2" in confirm.call_args.args[1] and "4 → 5" in confirm.call_args.args[1]
        backend.list_issues.return_value = []
        window.save()
        wait()
        backend.save_changes.assert_called_with(tmp_path / "outputs", "x", {"A2": "2", "B3": "5"})
        assert not window.changes and not window.table.get_children()
        root.show_review_count.assert_called_with(0)
        assert window.close()
    finally:
        root.destroy()


def test_focus_on_reported_field_without_guessing_a_fix():
    fields = [
        dict(group="Chuyến tàu", label="Tên tàu", value="Ship"),
        dict(group="Chuyến tàu", label="Rời cầu (ATD)", value=""),
        dict(group="QC · GW01", label="Mã cẩu", value="GW01"),
        dict(group="QC · GW06", label="Mã cẩu", value="GW06"),
        dict(group="Ngưng làm hàng · xếp", label="Đến", value=""),
    ]
    assert review.suggested_field(dict(scope="QC", reason="Mã GW06 không có"), fields) == 3
    assert review.suggested_field(dict(scope="Tàu", reason="Thiếu ATD"), fields) == 1
    assert review.suggested_field(dict(scope="Giờ ngưng", reason="Giờ âm"), fields) == 4


def test_history_and_undo_remain_available_without_issues(tmp_path, monkeypatch):
    root = new_root()
    root.withdraw()
    root.show_review_count = Mock()
    root._show_formula_notice = Mock()
    backend = SimpleNamespace(
        list_issues=Mock(return_value=[]),
        correction_history=Mock(return_value=[dict(
            id="v2", filename="sample.xlsx", active=True, undoable=True, saved="2026-01-01T01:00:00+00:00",
            reason="J12 · 10:30 → 11:00", path="", effect="Đang dùng",
        )]),
        undo_correction=Mock(return_value="Đã lấy lại bản trước."),
    )
    monkeypatch.setattr(review, "background", lambda window, action, success, failure: success(action()))
    monkeypatch.setattr(review.messagebox, "askyesno", Mock(side_effect=[False, True]))
    monkeypatch.setattr(review.messagebox, "showinfo", Mock())
    try:
        window = review.ReviewWindow(root, tmp_path, backend=backend)
        window.withdraw()
        window.history_btn.invoke()
        assert window.history_view and window.selected()["id"] == "v2"
        assert "J12" in window.detail.get("1.0", "end")
        window.primary.invoke()
        backend.undo_correction.assert_not_called()
        window.primary.invoke()
        backend.undo_correction.assert_called_once_with(tmp_path, "v2")
        assert not window.history_view and not window.table.get_children()
    finally:
        root.destroy()


@pytest.fixture
def after_write(tmp_path, monkeypatch):
    """Drive a real window through one committed write, then the given list read."""
    root = new_root()
    root.withdraw()
    root.show_review_count = Mock()
    root._show_formula_notice = Mock()
    root.processor_thread = None

    def synchronous(_window, task, success, failure):
        try:
            value = task()
        except Exception as error:
            failure(str(error))
        else:
            success(value)

    monkeypatch.setattr(review, "background", synchronous)
    row = dict(id="x", filename="sample.xlsx", vessel="Ship", voyage="01", reason="Sai giờ", path="",
               effect="Chưa nhập bản này")
    other = dict(row, id="y", filename="other.xlsx")
    backend = SimpleNamespace(
        edit_fields=Mock(return_value=[dict(key="A2", value="1", group="QC", label="A2", cell="A2")]),
        compare_revision=Mock(return_value=dict(filename="live.xlsx", vessel="Ship", voyage="01", modified="",
                                                incoming_modified="", edited=[], figures=[], report_id="v1")),
        correction_history=Mock(return_value=[dict(row, id="v2", active=True, undoable=True, saved="")]),
    )
    boxes = []

    def start(action, reread):
        def written(*_args, **_kwargs):
            backend.saving_during_write = window.saving
            return "Đã ghi."

        for name in WRITES.values():
            setattr(backend, name, Mock(side_effect=written))

        def listed(_root):
            backend.saving_during_read = window.saving
            if isinstance(reread, Exception):
                raise reread
            return reread

        backend.list_issues = Mock(return_value=[dict(row, conflict=action in ("replace", "keep")), other])
        window = review.ReviewWindow(root, tmp_path, backend=backend)
        window.withdraw()
        for kind in ("showinfo", "showwarning", "showerror"):
            monkeypatch.setattr(review.messagebox, kind, lambda title, text, kind=kind, **_: boxes.append(
                (kind, text, window.detail.get("1.0", "end").strip(), len(window.table.get_children()))))
        monkeypatch.setattr(review.messagebox, "askyesno", Mock(return_value=True))
        backend.list_issues = Mock(side_effect=listed)
        (window.history_btn if action == "undo" else window.primary).invoke()
        if action == "save":
            window.value.set("2")
        (window.keep if action == "keep" else window.primary).invoke()
        return window

    yield SimpleNamespace(start=start, root=root, backend=backend, boxes=boxes, other=other)
    root.destroy()


WRITES = {"save": "save_changes", "replace": "save_changes", "undo": "undo_correction", "keep": "keep_current"}


@pytest.mark.parametrize("action", WRITES)
def test_failed_reread_after_write_is_reported_once_as_saved(after_write, action):
    window = after_write.start(action, PermissionError("Thư mục đang bận"))
    write = getattr(after_write.backend, WRITES[action])
    write.assert_called_once()

    (kind, text, _detail, _count), = after_write.boxes
    assert kind == "showwarning" and "Đã ghi." in text and review.UNREAD in text
    assert "Đã lưu" in window.status.cget("text") and "Chưa hoàn tất" not in window.status.cget("text")
    # The main window keeps its last count. No number would look like nothing to review.
    after_write.root.show_review_count.assert_called_once_with(2)
    # Watch waits for `saving`, so it cannot take the store before the list is read.
    assert after_write.backend.saving_during_write and after_write.backend.saving_during_read
    assert not window.saving and not window.busy

    # An unread list never looks like an empty one, also after a search or a visit to the history.
    window.query.set("sample")
    assert window.detail.get("1.0", "end").strip() == review.UNREAD
    window.history_btn.invoke()
    window.secondary.invoke()
    assert window.detail.get("1.0", "end").strip() == review.UNREAD
    assert not window.table.get_children() and not window.total.cget("text")

    # Nothing left on screen can repeat the write.
    assert not window.comparison and not window.issue and not window.changes
    assert not window.keep.winfo_manager()
    for button in (window.primary, window.keep, window.export_btn, window.original):
        assert str(button.cget("state")) == "disabled"
        button.invoke()
    window.save()
    window.activate()
    write.assert_called_once()

    after_write.backend.list_issues.side_effect = [[after_write.other]]
    assert str(window.secondary.cget("state")) == "normal"
    window.secondary.invoke()
    assert len(window.table.get_children()) == 1 and "other.xlsx" in window.detail.get("1.0", "end")
    after_write.root.show_review_count.assert_called_with(1)
    write.assert_called_once()
    assert len(after_write.boxes) == 1


@pytest.mark.parametrize("action", WRITES)
def test_success_is_announced_over_the_list_already_read(after_write, action):
    window = after_write.start(action, [after_write.other])
    if action == "keep":
        assert not after_write.boxes and window.status.cget("text") == "Đã ghi."
    else:
        (kind, text, detail, count), = after_write.boxes
        assert (kind, text, count) == ("showinfo", "Đã ghi.", 1)
        assert "Không có báo cáo" not in detail
    assert len(window.table.get_children()) == 1


def test_empty_list_after_write_still_says_nothing_to_review(after_write):
    window = after_write.start("save", [])
    assert "Không có báo cáo cần kiểm tra." in window.detail.get("1.0", "end")
    assert window.total.cget("text") == "0 / 0"


def test_failed_reload_after_import_leaves_no_stale_row_and_no_second_box(after_write):
    window = after_write.start("save", [after_write.other])
    after_write.boxes.clear()
    after_write.backend.list_issues.side_effect = PermissionError("Thư mục đang bận")
    window.reload_after_import()
    assert not after_write.boxes and not window.table.get_children() and not window.busy
    assert window.detail.get("1.0", "end").strip() == review.UNREAD
    assert "Vừa nhập thêm báo cáo" in window.status.cget("text")
    assert str(window.primary.cget("state")) == "disabled"

    # A refresh that fails too is a failed read, never an unfinished save.
    window.secondary.invoke()
    assert [box[0] for box in after_write.boxes] == ["showerror"]
    assert window.status.cget("text") == "Chưa đọc được danh sách. Bấm Làm mới để thử lại."
    assert window.detail.get("1.0", "end").strip() == review.UNREAD


def test_first_read_failure_does_not_look_empty(after_write, monkeypatch):
    monkeypatch.setattr(review.messagebox, "showerror", Mock())
    after_write.backend.list_issues = Mock(side_effect=PermissionError("Thư mục đang bận"))
    window = review.ReviewWindow(after_write.root, after_write.root.tk.eval("pwd"), backend=after_write.backend)
    window.withdraw()
    review.messagebox.showerror.assert_called_once()
    assert window.detail.get("1.0", "end").strip() == review.UNREAD
