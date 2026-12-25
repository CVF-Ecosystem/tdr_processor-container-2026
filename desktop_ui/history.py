"""Small, bounded local import journal, separate from the source of truth."""
import logging
import sqlite3
from contextlib import closing
from datetime import datetime
from tkinter import ttk, Toplevel
from .main_view import history_rows
from utils.sqlite_uri import sqlite_uri


class History:
    def __init__(self, root):
        self.path = root / ".tdr-imports.sqlite3"

    def recent(self, limit=60):
        if not self.path.is_file() or self.path.is_symlink():
            return []
        try:
            with closing(sqlite3.connect(sqlite_uri(self.path, "?mode=ro"), uri=True, timeout=.2)) as db:
                return db.execute("SELECT at, name, result, tone FROM imports ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        except sqlite3.Error:
            logging.warning("Không đọc được lịch sử nhập.")
            return []

    def record(self, state):
        rows = history_rows(state, datetime.now().strftime("%d/%m/%Y %H:%M"))
        if not rows or self.path.is_symlink():
            return
        try:
            with closing(sqlite3.connect(self.path, timeout=.2)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS imports(id INTEGER PRIMARY KEY, at TEXT, name TEXT, result TEXT, tone TEXT)")
                db.executemany("INSERT INTO imports(at,name,result,tone) VALUES(?,?,?,?)", reversed(rows))
                db.execute("DELETE FROM imports WHERE id <= (SELECT max(id)-5000 FROM imports)")
        except sqlite3.Error:
            logging.warning("Không ghi được lịch sử nhập.")

    def show(self, parent):
        win = Toplevel(parent)
        win.title("Lịch sử nhập · 5.000 dòng gần nhất")
        win.geometry("760x440")
        table = ttk.Treeview(win, columns=("at", "name", "result"), show="headings")
        for key, label, width in (("at", "Thời gian", 150), ("name", "Báo cáo", 390), ("result", "Kết quả", 170)):
            table.heading(key, text=label)
            table.column(key, width=width)
        scroll = ttk.Scrollbar(win, command=table.yview)
        scroll.pack(side="right", fill="y")
        table.configure(yscrollcommand=scroll.set)
        table.pack(fill="both", expand=True)
        for at, name, result, _ in self.recent(5000):
            table.insert("", "end", values=(at, name, result))
        win.bind("<Escape>", lambda _: win.destroy())
