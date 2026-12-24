"""Desktop review of TDR imports. Keep editing, file I/O and publication separate."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

UNREAD = "Chưa đọc lại được danh sách, có thể vẫn còn báo cáo cần kiểm tra. Bấm Làm mới để xem lại."


def file_count(issues):
    return len({row["id"] for row in issues})


def suggested_field(issue, fields):
    """Open near the reported problem. Never choose corrected values."""
    scope, reason = issue.get("scope"), issue["reason"]
    for index, row in enumerate(fields):
        if scope == "QC" and "Mã cẩu" in row["label"] and row["value"] and f"Mã {row['value']} " in reason:
            return index
        if scope == "Tàu" and not row["value"] and "ATD" in row["label"] and "ATD" in reason:
            return index
        if scope == "Giờ ngưng" and row["group"] in ("Ngưng làm hàng · dỡ", "Ngưng làm hàng · xếp") and not row["value"]:
            return index
    prefix = {"QC": "QC ·", "Giờ ngưng": "Ngưng làm hàng ·", "Tàu": "Chuyến tàu"}.get(scope)
    return next((i for i, r in enumerate(fields) if prefix and r["group"].startswith(prefix)), 0)


def background(window, task, success, failure):
    """The worker never calls Tcl, including on shutdown."""
    results = SimpleQueue()

    def run():
        try:
            results.put((success, task()))
        except Exception as error:
            results.put((failure, str(error) or "Không thể hoàn tất thao tác."))

    def poll():
        try:
            callback, value = results.get_nowait()
        except Empty:
            window.after(75, poll)
        else:
            callback(value)

    Thread(target=run, daemon=True).start()
    window.after(75, poll)


def open_source(path):
    source = Path(path)
    if (not source.is_absolute() or source.suffix.lower() != ".xlsx"
            or source.resolve().suffix.lower() != ".xlsx" or not source.is_file()):
        raise ValueError("Không tìm thấy tệp .xlsx gốc. Kiểm tra lại đường dẫn.")
    os.startfile(str(source))


class ReviewWindow(tk.Toplevel):
    def __init__(self, parent, root, *, backend=None):
        super().__init__(parent)
        if backend is None:
            from utils import corrections as backend
        self.backend = backend
        self.root = Path(root)
        self.rows = []
        self.unread = UNREAD  # Why an empty list does not mean "nothing to review".
        self.fields = []
        self.history_rows = []
        self.history_view = False
        self.comparison = None
        self.changes = {}
        self.issue = self.active_field = None
        self.busy = self.saving = False
        self.title("Kiểm tra báo cáo TDR")
        scale = self.winfo_fpixels("1i") / 96
        self.geometry(f"{min(round(1000 * scale), self.winfo_screenwidth()-48)}x"
                      f"{min(round(640 * scale), self.winfo_screenheight()-118)}")
        self.minsize(730, 490)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _: self.back() if self.issue or self.history_view else self.close())
        self.bind("<Control-f>", lambda _: self.search.focus_set())
        self.bind("<Control-s>", lambda _: self.save() if self.issue else None)

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(3, weight=1)
        self.heading = ttk.Label(frame, text="Báo cáo cần kiểm tra", font=("Segoe UI", 14, "bold"))
        self.heading.grid(row=0, column=0, sticky="ew")
        self.heading.configure(width=1)
        self.detail = tk.Text(frame, height=4, width=1, wrap="word", relief="flat", font="TkDefaultFont",
                              background="#edf2fb", foreground="#142754", padx=8, pady=5, state="disabled")
        self.detail.grid(row=1, column=0, sticky="ew", pady=8)
        scroll = ttk.Scrollbar(frame, command=self.detail.yview)
        scroll.grid(row=1, column=1, sticky="ns", pady=8)
        self.detail.configure(yscrollcommand=scroll.set)
        bar = ttk.Frame(frame)
        bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.search_label = ttk.Label(bar, text="Tìm tệp, tàu, chuyến hoặc lỗi")
        self.search_label.pack(side="left")
        self.query = tk.StringVar(self)
        self.search = ttk.Entry(bar, textvariable=self.query)
        self.search.pack(side="left", expand=True, fill="x", padx=8)
        self.query.trace_add("write", self.render)
        self.total = ttk.Label(bar)
        self.total.pack(side="right")

        self.table = ttk.Treeview(frame, height=6, selectmode="browse", show="headings")
        self.table.grid(row=3, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(frame, command=self.table.yview)
        vertical.grid(row=3, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(frame, orient="horizontal", command=self.table.xview)
        horizontal.grid(row=4, column=0, sticky="ew")
        self.table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.table.bind("<<TreeviewSelect>>", self.select)
        self.table.bind("<Double-Button-1>", self.activate)
        self.table.bind("<Return>", self.activate)
        self.table.tag_configure("changed", foreground="#145733", background="#e2f5e8")

        self.edit = ttk.Frame(frame)
        self.edit.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        self.edit.columnconfigure(1, weight=1)
        self.prompt = ttk.Label(self.edit, text="Giá trị mới")
        self.prompt.grid(row=0, column=0, sticky="w")
        self.value = tk.StringVar(self)
        self.value.trace_add("write", self.track)
        self.entry = ttk.Entry(self.edit, textvariable=self.value)
        self.entry.grid(row=0, column=1, sticky="ew", padx=8)
        self.entry.bind("<Return>", lambda _: self.table.focus_set())
        ttk.Button(self.edit, text="Đặt lại ô", command=self.undo).grid(row=0, column=2)
        self.edit.grid_remove()

        self.status = ttk.Label(frame, foreground="#30426c")
        frame.bind("<Configure>", lambda event: self.status.configure(wraplength=max(160, event.width - 36)))
        self.status.grid(row=6, column=0, sticky="ew", pady=(6, 0))
        self.actions = ttk.Frame(frame)
        self.actions.grid(row=7, column=0, sticky="ew", pady=(8, 0))
        self.primary = ttk.Button(self.actions, text="Sửa trên ứng dụng", command=self.activate)
        self.primary.pack(side="right")
        self.original = ttk.Button(self.actions, text="Mở Excel gốc", command=self.open)
        self.original.pack(side="right", padx=8)
        self.export_btn = ttk.Button(self.actions, text="Xuất danh sách Excel", command=self.export)
        self.export_btn.pack(side="left")
        self.secondary = ttk.Button(self.actions, text="Làm mới", command=self.reload)
        self.secondary.pack(side="left", padx=8)
        self.history_btn = ttk.Button(self.actions, text="Lịch sử sửa", command=self.history)
        self.history_btn.pack(side="left")
        self.keep = ttk.Button(self.actions, text="Giữ bản đang dùng", command=self.keep_current)
        self.reload()

    def note(self, *lines):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", "\n".join(str(line) for line in lines if line))
        self.detail.configure(state="disabled")

    def run(self, text, task, success, failure=None):
        if self.busy:
            return
        self.busy = True
        self.status.configure(text=text)
        self.buttons()

        def finish(value, failed=False):
            self.busy = self.saving = False
            self.buttons()
            if failed and failure:
                failure(value)
            elif failed:
                self.status.configure(text="Chưa hoàn tất. Kiểm tra thông tin rồi thử lại.")
                messagebox.showerror("Kiểm tra báo cáo", value, parent=self)
            else:
                self.status.configure(text="")
                success(value)

        background(self, task, finish, lambda error: finish(error, True))

    def buttons(self):
        row = self.selected()
        primary = (bool(row and row["undoable"]) if self.history_view
                   else bool(self.changes or self.comparison) if self.issue else bool(row))
        for widget, enabled in (
            (self.primary, primary),
            (self.export_btn, bool(self.history_rows if self.history_view else self.rows)),
            (self.original, bool((self.issue or row or {}).get("path"))),
            (self.history_btn, True), (self.keep, bool(self.comparison)),
            (self.secondary, True), (self.entry, bool(self.active_field)), (self.search, True),
        ):
            widget.configure(state="normal" if enabled and not self.busy else "disabled")

    def reload(self, notice="", *, done=None, failure=None):
        def failed(error):
            if not self.rows:
                self.show_unread()
            self.status.configure(text="Chưa đọc được danh sách. Bấm Làm mới để thử lại.")
            messagebox.showerror("Kiểm tra báo cáo", error, parent=self)

        def loaded(rows):
            self.rows, self.unread = rows, ""
            self.master.show_review_count(file_count(rows))
            self.set_page()
            self.status.configure(text=notice or "Sửa trực tiếp hoặc sửa tệp Excel gốc rồi nhập lại.")
            if done:
                done()

        self.run("Đang kiểm tra danh sách…", lambda: self.backend.list_issues(self.root), loaded, failure or failed)

    def show_unread(self, text=UNREAD):
        """Leave no row to act on, and never look like an empty list."""
        self.rows, self.unread = [], text
        self.set_page()

    def reload_after_import(self):
        """The main window already reports the import, so a failed read adds no second box."""
        def failed(error):
            logging.warning("Đã nhập nhưng chưa đọc lại được danh sách cần kiểm tra: %s", error)
            self.show_unread()
            self.status.configure(text="Vừa nhập thêm báo cáo. Danh sách chưa đọc lại được, bấm Làm mới.")

        self.reload(failure=failed)

    def reload_after_write(self, result, notice, done=None):
        """The write is committed. Report it once, even when the list cannot be read back."""
        def failed(error):
            logging.warning("Đã lưu nhưng chưa đọc lại được danh sách cần kiểm tra: %s", error)
            self.show_unread()
            self.status.configure(text="Đã lưu. Danh sách chưa đọc lại được, bấm Làm mới.")
            messagebox.showwarning("Đã lưu, chưa đọc lại được danh sách", f"{result}\n\n{UNREAD}", parent=self)

        self.show_unread("Đã lưu. Đang đọc lại danh sách…")
        self.saving = True  # Hold imports back until the list has been read.
        self.reload(notice, done=done, failure=failed)

    def set_page(self, issue=None, fields=(), *, comparison=None, history=False):
        self.issue, self.fields = issue, fields
        self.comparison, self.history_view = comparison, history
        self.active_field = None
        self.changes.clear()
        self.detail.configure(height=8 if comparison else 4)
        self.keep.pack_forget()
        self.history_btn.pack_forget()
        if issue:
            self.table.delete(*self.table.get_children())
            self.heading.configure(text=("Đối chiếu · " if comparison else "Sửa báo cáo · ") + issue["filename"])
            self.search_label.configure(text="Tìm nhóm, tên trường hoặc ô")
            self.edit.grid()
            self.export_btn.pack_forget()
            self.secondary.configure(text="Quay lại", command=self.back)
            self.primary.configure(text="Dùng Excel mới" if comparison else "Lưu và tính lại", command=self.save)
            if comparison:
                self.keep.pack(side="left", padx=8)
            columns = [("group", "Nhóm", 170), ("cell", "Ô", 65), ("label", "Thông tin", 170),
                       ("value", "Trước khi sửa", 165), ("new", "Sau khi sửa", 165)]
        elif history:
            self.heading.configure(text="Lịch sử sửa báo cáo")
            self.search_label.configure(text="Tìm tệp, chuyến hoặc ô đã sửa")
            self.edit.grid_remove()
            self.export_btn.pack(side="left", before=self.secondary)
            self.secondary.configure(text="Quay lại", command=self.back)
            self.primary.configure(text="Hoàn tác lần sửa", command=self.restore)
            columns = [("filename", "Tệp Excel", 220), ("vessel", "Tàu", 120), ("voyage", "Chuyến", 75),
                       ("saved", "Lưu lúc (UTC)", 180), ("effect", "Trạng thái", 120),
                       ("reason", "Ô đã sửa", 240)]
        else:
            self.heading.configure(text="Báo cáo cần kiểm tra")
            self.search_label.configure(text="Tìm tệp, tàu, chuyến hoặc lỗi")
            self.edit.grid_remove()
            self.export_btn.pack(side="left", before=self.secondary)
            self.secondary.configure(text="Làm mới", command=self.reload)
            self.primary.configure(text="Sửa trên ứng dụng", command=self.activate)
            self.history_btn.pack(side="left")
            columns = [("filename", "Tệp Excel", 225), ("vessel", "Tàu", 120), ("voyage", "Chuyến", 75),
                       ("effect", "Ảnh hưởng", 145), ("reason", "Lý do cần kiểm tra", 300)]
        self.table.configure(columns=[key for key, _, _ in columns])
        for key, label, pixels in columns:
            self.table.heading(key, text=label, anchor="w")
            self.table.column(key, width=pixels, minwidth=pixels)
        self.query.set("")
        self.table.xview_moveto(0)

    def render(self, *_):
        self.table.delete(*self.table.get_children())
        self.active_field = None
        self.value.set("")
        self.prompt.configure(text="Giá trị mới")
        query = self.query.get().strip().casefold()
        records = self.records()
        for index, row in enumerate(records):
            if query and query not in " ".join(str(value) for value in row.values()).casefold():
                continue
            self.table.insert("", "end", iid=str(index))
            self.fill(index, row)
        items = self.table.get_children()
        unread = "" if self.issue or self.history_view else self.unread
        self.total.configure(text="" if unread else f"{len(items)} / {len(records)}")
        if items:
            first = suggested_field(self.issue, self.fields) if self.issue and not query else 0
            self.table.selection_set(items[first])
            self.table.focus(items[first])
            self.table.see(items[first])
        else:
            self.note(unread if unread else "Không có kết quả phù hợp." if query else
                      "Chưa có lịch sử sửa." if self.history_view else "Không có báo cáo cần kiểm tra.")
        self.select()

    def fill(self, index, row):
        edited = self.issue and row["key"] in self.changes
        self.table.item(str(index), values=tuple(
            self.changes[row["key"]] or "(để trống)" if key == "new" and edited else row.get(key, "")
            for key in self.table["columns"]
        ), tags=("changed",) if edited else ())

    def selected(self):
        selected = self.table.selection()
        if selected:
            index = int(selected[0])
            records = self.records()
            if index < len(records):
                return records[index]

    def records(self):
        return self.history_rows if self.history_view else self.fields if self.issue else self.rows

    def select(self, _event=None):
        row = self.selected()
        report = self.issue or row
        if self.comparison:
            comparison = self.comparison
            self.note(f"Đang dùng {comparison['filename']} · {comparison['vessel']} · {comparison['voyage']}",
                      *comparison["figures"], *comparison["edited"],
                      f"Excel đang dùng lưu lúc {comparison['modified'] or 'chưa rõ'}",
                      f"Excel mới lưu lúc {comparison['incoming_modified'] or 'chưa rõ'}",
                      self.issue["reason"])
        elif self.history_view and row:
            self.note(row["reason"], row["effect"],
                      "Có thể lấy lại bản hợp lệ ngay trước lần sửa." if row["undoable"] else
                      "Bản này chưa có phiên bản hợp lệ trước đó để hoàn tác." if row["active"] else "")
        elif report:
            self.note(report["reason"], report.get("hint"), report["effect"], report.get("location"),
                      report.get("path") or report["filename"])
            if not self.issue:
                self.primary.configure(text="Đối chiếu bản Excel" if row.get("conflict") else "Sửa trên ứng dụng")
        if self.issue and row:
            self.active_field = None
            self.value.set(self.changes.get(row["key"], row["value"]))
            self.active_field = row
            self.prompt.configure(text=f"Giá trị mới · {row['cell']}")
        self.buttons()

    def activate(self, _event=None):
        if self.busy or not self.selected():
            return
        if self.history_view:
            self.restore()
            return
        if self.issue:
            self.entry.focus_set()
            self.entry.selection_range(0, "end")
            return
        row = self.selected()

        def load():
            comparison = self.backend.compare_revision(self.root, row["id"]) if row.get("conflict") else None
            return self.backend.edit_fields(self.root, row["id"]), comparison

        def loaded(result):
            fields, comparison = result
            if not fields and not comparison:
                self.note(row["reason"], row.get("hint"), "Cần sửa Excel gốc rồi nhập lại.")
                return
            self.set_page(row, fields, comparison=comparison)
            self.status.configure(text="Chọn từng dòng để sửa. Ngày giờ theo mẫu 29/04/2026 14:30. Tệp gốc được giữ nguyên.")

        self.run("Đang đọc các ô có thể sửa…", load, loaded)

    def history(self):
        def loaded(rows):
            self.history_rows = rows
            self.set_page(history=True)
            self.status.configure(text="Giữ hoặc sao lưu cả thư mục kết quả để khôi phục báo cáo và lịch sử sửa.")
        self.run("Đang đọc lịch sử sửa…", lambda: self.backend.correction_history(self.root), loaded)

    def restore(self):
        row = self.selected()
        if self.busy or not row or not row["undoable"]:
            return
        if messagebox.askyesno("Hoàn tác lần sửa", f"{row['filename']}\n\n{row['reason']}\n\n"
                               "Lấy lại báo cáo hợp lệ ngay trước lần sửa này?",
                               parent=self, default=messagebox.NO):
            self.saving = True
            self.run("Đang lấy lại bản trước…", lambda: self.backend.undo_correction(self.root, row["id"]),
                     self.saved)

    def keep_current(self):
        if self.busy or not self.comparison:
            return
        report_id, issue_id = self.comparison["report_id"], self.issue["id"]
        self.saving = True
        self.run("Đang lưu lựa chọn…", lambda: self.backend.keep_current(self.root, issue_id, report_id),
                 lambda result: self.reload_after_write(result, result))

    def track(self, *_):
        field = self.active_field
        if not field or self.busy:
            return
        value = self.value.get().strip()
        if value == field["value"]:
            self.changes.pop(field["key"], None)
        else:
            self.changes[field["key"]] = value
        self.fill(int(self.table.selection()[0]), field)
        self.status.configure(text=f"Đã sửa {len(self.changes)} ô. Lưu để cập nhật số liệu. Tệp Excel gốc được giữ nguyên.")
        self.buttons()

    def undo(self):
        if self.active_field and not self.busy:
            self.value.set(self.active_field["value"])

    def save(self):
        if self.busy or (not self.changes and not self.comparison):
            return
        if self.master.processor_thread and self.master.processor_thread.is_alive():
            messagebox.showinfo("Chờ nhập xong", "Ứng dụng đang nhập báo cáo. Hãy thử lưu lại sau.", parent=self)
            return
        changes = self.changes.copy()
        lines = [f"{r['cell']} · {r['label']}   {r['value'] or '(trống)'} → {changes[r['key']] or '(trống)'}"
                 for r in self.fields if r["key"] in changes]
        title = "Dùng Excel mới thay bản đang dùng?" if self.comparison else "Cập nhật báo cáo"
        if self.comparison:
            more = len(self.comparison["figures"]) - 8
            lines = [f"Thay bản đang dùng {self.comparison['filename']}. Bản trước sẽ nằm trong lịch sử.",
                     *self.comparison["figures"][:8],
                     *([f"Còn {more} chỗ khác nhau. Xem đủ ở khung phía trên."] if more > 0 else []),
                     *self.comparison["edited"], *lines]
        if not messagebox.askyesno(
            title, f"{self.issue['filename']}\n\n" + "\n".join(lines) +
            "\n\nLưu vào kho và tính lại số liệu? Tệp Excel gốc được giữ nguyên.",
            parent=self, default=messagebox.NO,
        ):
            return
        self.saving = True
        issue_id = self.issue["id"]
        options = {"replace_id": self.comparison["report_id"]} if self.comparison else {}
        self.run("Đang kiểm tra và tính lại…",
                 lambda: self.backend.save_changes(self.root, issue_id, changes, **options), self.saved)

    def saved(self, result):
        self.master._show_formula_notice()
        self.reload_after_write(
            result, "Đã lưu. Làm mới Dashboard để xem kết quả.",
            lambda: messagebox.showinfo("Đã cập nhật báo cáo", result, parent=self))

    def open(self):
        row = self.issue or self.selected()
        if row and not self.busy:
            self.run("Đang mở Excel…", lambda: open_source(row["path"]), lambda _: None)

    def export(self):
        if self.busy:
            return
        name = filedialog.asksaveasfilename(parent=self, title="Xuất tất cả lỗi cần kiểm tra",
                                          initialfile="TDR_can_kiem_tra.xlsx", defaultextension=".xlsx",
                                          filetypes=[("Excel", "*.xlsx")])
        if not name:
            return
        watch = getattr(self.master, "watcher", None)
        watch_path = watch.path if watch else self.root.parent / "data_input"

        def write():
            if Path(name).resolve().is_relative_to(watch_path.resolve()):
                raise ValueError("Chọn nơi lưu bên ngoài thư mục tự động nhập báo cáo.")
            return self.backend.export_issues(self.root, Path(name))

        self.run("Đang xuất danh sách…", write,
                 lambda count: messagebox.showinfo("Đã xuất Excel", f"{count} mục cần kiểm tra\n{name}", parent=self))

    def discard(self):
        return not self.changes or messagebox.askyesno(
            "Chưa lưu thay đổi", "Bỏ các thay đổi chưa lưu?", parent=self, default=messagebox.NO)

    def back(self):
        if not self.busy and self.discard():
            self.set_page()

    def close(self):
        if self.busy or not self.discard():
            return False
        self.master.review_window = None
        self.destroy()
        return True
