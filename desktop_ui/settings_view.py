"""Settings window: the body scrolls, Lưu stays in view. Values belong to the caller (Tk variables)."""
from __future__ import annotations

import tkinter as tk

from . import theme as T

FIELDS = ("schedule_enabled", "schedule_time", "email_enabled", "recipient_email",
          "smtp_server", "smtp_port", "smtp_user", "smtp_pass")


class SettingsView:
    def __init__(self, parent, values, actions, *, credentials_saved=False):
        self.actions = dict(actions)
        self.values = values
        win = self.window = T.Toplevel(parent, bg=T.BG)
        win.title("Cài đặt")
        win.transient(parent)
        s = T.scale(win)
        px = lambda n: round(n * s)  # noqa: E731
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        win.bind("<Escape>", lambda _: self.cancel())

        foot = T.Frame(win, bg=T.HEAD, highlightthickness=1, highlightbackground=T.LINE)
        foot.pack(side="bottom", fill="x")
        T.SoftButton(foot, "Hủy", self.cancel).pack(side="right", padx=(0, px(6)), pady=px(2))
        T.SoftButton(foot, "Lưu", lambda: self._call("save"), "main", width=92).pack(side="right", pady=px(2))
        self.error = T.Label(foot, bg=T.HEAD, fg=T.BAD, font=T.font(10, "bold"), anchor="w", justify="left",
                              wraplength=px(240))
        self.error.pack(side="left", fill="x", expand=True, padx=px(12))
        self.error.bind("<Configure>", lambda e: self.error.configure(wraplength=max(e.width - px(4), px(80))))

        canvas = T.Canvas(win, bg=T.BG, highlightthickness=0)
        bar = tk.Scrollbar(win, command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        body = T.Frame(canvas, bg=T.BG)
        item = canvas.create_window(0, 0, window=body, anchor="nw")
        canvas.pack(side="left", fill="both", expand=True)

        def fit(event):
            canvas.itemconfigure(item, width=event.width)
            if event.height < body.winfo_reqheight():  # the scroll bar shows only when part of the form is hidden
                bar.pack(side="right", fill="y", before=canvas)
            else:
                bar.pack_forget()

        canvas.bind("<Configure>", fit)
        canvas.bind_all("<MouseWheel>", lambda e: canvas.winfo_exists() and canvas.yview_scroll(-e.delta // 120, "units"))

        def group(title):
            box = T.Frame(body, bg=T.CARD, highlightthickness=1, highlightbackground=T.LINE)
            box.pack(fill="x", padx=px(14), pady=(px(12), 0))
            inner = T.Frame(box, bg=T.CARD)
            inner.pack(fill="x", padx=px(14), pady=px(12))
            inner.columnconfigure(1, weight=1)
            return inner

        def field(box, row, label, key, width=30, show="", hint=""):
            T.Label(box, text=label, bg=T.CARD, fg=T.INK, font=T.font(10), anchor="w").grid(
                row=row, column=0, sticky="w", pady=px(4), padx=(0, px(12)))
            T.SunkEntry(box, values[key], width=width, show=show).grid(row=row, column=1, sticky="w", pady=px(4))
            if hint:
                T.Label(box, text=hint, bg=T.CARD, fg=T.QUIET, font=T.font(9), anchor="w").grid(
                    row=row + 1, column=1, sticky="w")

        def switch(box, text, key):
            sw = T.Switch(box, text, lambda on: (values[key].set(on), sw.set(on=on)))
            sw.set(on=values[key].get())
            sw.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, px(4)))

        g = group("lich")
        switch(g, "Nhập theo giờ mỗi ngày", "schedule_enabled")
        field(g, 1, "Bắt đầu lúc", "schedule_time", width=8, hint="Ví dụ 08:00. Nhập các báo cáo có trong thư mục data_input.")

        g = group("thu")
        switch(g, "Gửi email sau mỗi lần nhập", "email_enabled")
        field(g, 1, "Người nhận", "recipient_email")
        field(g, 2, "Máy chủ gửi thư", "smtp_server")
        field(g, 3, "Cổng", "smtp_port", width=8)
        field(g, 4, "Tài khoản", "smtp_user")
        field(g, 5, "Mật khẩu", "smtp_pass", show="•",
              hint="Đã lưu trong Windows. Nhập để đổi." if credentials_saved else "Lưu trong Windows, không ghi vào tệp cài đặt.")
        row = T.Frame(g, bg=T.CARD)
        row.grid(row=7, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
        if "test_mail" in self.actions:
            T.SoftButton(row, "Gửi thử", lambda: self._call("test_mail")).pack(side="left")
        if "clear_credentials" in self.actions and credentials_saved:
            T.SoftButton(row, "Xóa tài khoản đã lưu", lambda: self._call("clear_credentials")).pack(side="left")
        T.Frame(body, bg=T.BG, height=px(12)).pack()

        body.update_idletasks()
        canvas.configure(scrollregion=(0, 0, body.winfo_reqwidth(), body.winfo_reqheight()))
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=(0, 0, e.width, e.height)))
        width = max(body.winfo_reqwidth(), px(480))
        need = body.winfo_reqheight() + foot.winfo_reqheight()
        height = min(need, win.winfo_screenheight() - px(120))
        win.geometry(f"{width}x{height}")
        win.minsize(px(420), px(240))

    def _call(self, name):
        self.show_error("")
        action = self.actions.get(name)
        return action() if action else None

    def show_error(self, text):
        """Say what to correct beside Lưu, in place of a dialog."""
        self.error.configure(text=text, fg=T.BAD)

    def show_note(self, text, good=False):
        """Say what is going on or went well, in the same place."""
        self.error.configure(text=text, fg=T.GOOD if good else T.INK)

    def cancel(self):
        if not self._call("cancel"):
            self.close()

    def close(self):
        self.window.unbind_all("<MouseWheel>")
        self.window.destroy()


def open_settings(parent, values, actions, **options) -> SettingsView:
    """values: Tk variables named in FIELDS. actions: save(), cancel() (restore drafts; return True if it closes
    the window itself), optional test_mail(), clear_credentials()."""
    return SettingsView(parent, values, actions, **options)
