"""Main window. mount(parent, actions) builds it, view.render(state) shows a DesktopState.
The view never imports reports itself: every command goes through `actions`."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from tkinter import filedialog

from utils.desktop_state import DesktopState, Phase

from . import theme as T

HIDE_NOTICE = ("Ứng dụng TDR vẫn đang chạy",
               "Bấm biểu tượng ở góc phải màn hình để mở lại hoặc chọn Thoát.")
EXCEL = (".xlsx", ".xls")
FINISHED = (Phase.IMPORTED, Phase.UNCHANGED, Phase.REVIEW, Phase.WAIT_EXCEL, Phase.ERROR)
SOURCE = {"watch": "Tự nhận từ thư mục data_input", "schedule": "Nhập theo giờ hẹn", "manual": ""}


def _name(report):
    pair = " · ".join(x for x in (report.vessel, report.voyage) if x)
    return pair or report.filename


REPLACED = "Đã thay số cũ của {} chuyến. Bản cũ nằm trong Lịch sử sửa."


def card(state: DesktopState, *, drop=True, can_retry=False, can_cancel=False):
    """What the status card says. Pure, so it can be checked without a window.
    Returns kind ('', ok, warn, bad), title, lines, buttons [(label, action name)], progress or None."""
    kind, lines, buttons, progress = "", [], [], None
    p = state.phase
    if p == Phase.IMPORTING:
        title, progress = "Đang nhập báo cáo", state.progress
        lines = [x for x in (SOURCE.get(state.source, ""),) if x]
    elif p == Phase.IMPORTED:
        kind = "ok"
        if len(state.reports) == 1:
            title, lines = "Đã nhập " + _name(state.reports[0]), [state.reports[0].filename]
        else:
            title = f"Đã nhập {state.processed} báo cáo"
            lines = [_name(r) for r in state.reports[:3]]
            if len(state.reports) > 3:
                lines.append(f"và {len(state.reports) - 3} báo cáo khác")
        if state.unchanged:
            lines.append(f"{state.unchanged} tệp đã nhập trước đó, không đổi.")
        if state.replaced:
            lines.append(REPLACED.format(state.replaced))
    elif p == Phase.UNCHANGED:
        title = "Không có báo cáo mới"
        if state.unchanged:
            lines = [f"{state.unchanged} tệp đã nhập trước đó, không có gì thay đổi."]
    elif p == Phase.REVIEW:
        kind = "warn"
        if state.issues:
            title = (f"Đã nhập {state.processed}, còn {len(state.issues)} tệp chưa nhập" if state.processed
                     else f"{len(state.issues)} tệp chưa nhập được")
            lines = [f"{r.filename}: {r.reason}" for r in state.issues[:2]]
            if len(state.issues) > 2:
                lines.append(f"và {len(state.issues) - 2} tệp khác " +
                             ("chưa nhập được" if state.review_notice else "trong Cần kiểm tra"))
        else:
            title = (f"Đã nhập {state.processed} báo cáo" if state.processed else "Không có báo cáo mới") + (
                ", chưa cập nhật danh sách cần kiểm tra" if state.review_notice else ", có số liệu cần đối chiếu")
            doubtful = [r for r in state.reports if r.needs_check]
            lines = [_name(r) for r in (doubtful or state.reports)[:2]]
            if len(doubtful) > 2:
                lines.append(f"và {len(doubtful) - 2} báo cáo khác trong Cần kiểm tra")
        if state.replaced:
            lines.append(REPLACED.format(state.replaced))
        if state.review_notice:
            lines.append(state.review_notice)
        buttons = [("Mở Cần kiểm tra", "open_review")]
    elif p == Phase.WAIT_EXCEL:
        kind, title = "warn", "Đóng Excel để ghi tiếp"
        if state.retrying:
            lines = ["Tệp kết quả đang mở trong Excel. Lưu và đóng tệp đó.",
                     "Ứng dụng tự ghi tiếp, không cần chọn lại báo cáo."]
        else:
            lines = ["Tệp kết quả đang mở trong Excel. Lưu và đóng tệp đó" +
                     (", rồi bấm Nhập lại." if can_retry else ", rồi chọn lại báo cáo.")]
            if can_retry:
                buttons = [("Nhập lại", "retry")]
        if can_cancel and (state.retrying or can_retry):
            buttons.append(("Bỏ lần nhập này", "cancel_retry"))
    elif p == Phase.MISSING_FOLDER:
        kind, title, lines = "warn", "Không thấy thư mục tự nhận", [state.message]
        if state.watching:
            lines.append("Ứng dụng tự nhận lại khi thư mục có trở lại.")
    elif p == Phase.MISSING_STORE:
        kind, title, lines = "bad", "Tạm dừng nhập báo cáo", [state.message]
    elif p == Phase.ERROR:
        kind, title, lines = "bad", "Chưa nhập được", [state.message]
    else:
        title = "Chọn báo cáo TDR để nhập"
        if state.message and state.message != DesktopState().message:
            lines = [state.message]
        else:
            lines = [("Kéo tệp Excel vào cửa sổ này hoặc bấm Chọn tệp. " if drop else "Bấm Chọn tệp. ") +
                     "Muốn kiểm tra lại nhiều báo cáo thì chọn thư mục."]
    return dict(kind=kind, title=title, lines=lines, buttons=buttons, progress=progress)


def history_rows(state: DesktopState, at: str):
    """Lines added to 'Nhập gần đây' when one import ends: (time, what, result, tone)."""
    rows = [(at, _name(r), "Đã nhập", "ok") for r in state.reports]
    rows += [(at, r.filename, "Cần kiểm tra", "warn") for r in state.issues]
    if state.phase == Phase.WAIT_EXCEL:
        rows.append((at, "Chưa ghi được kết quả", "Chờ đóng Excel", "warn"))
    elif state.phase == Phase.ERROR:
        rows.append((at, "Lần nhập bị lỗi", "Chưa nhập", "warn"))
    if state.unchanged:
        rows.append((at, f"{state.unchanged} tệp đã nhập trước đó", "Không đổi", ""))
    return rows


def close_plan(state: DesktopState, schedule_on: bool, has_tray: bool) -> str:
    """B7. wait = an import is being written, finish it first. hide = keeps working in the tray. quit = leave."""
    if state.phase == Phase.IMPORTING:
        return "wait"
    return "hide" if has_tray and (state.watching or schedule_on) else "quit"


def next_run_text(when, now=None):
    if not when:
        return ""
    now = now or datetime.now()
    days = (when.date() - now.date()).days
    day = {0: "hôm nay", 1: "ngày mai"}.get(days, when.strftime("ngày %d/%m"))
    return f"Giờ hẹn kế tiếp: {when:%H:%M} {day}"


def report_files(folder: Path):
    """Excel reports directly inside a folder. Temporary files written by Excel are left out."""
    return sorted(p for p in folder.iterdir()
                  if p.is_file() and p.suffix.lower() in EXCEL and not p.name.startswith("~$"))


class MainView:
    def __init__(self, parent, actions, *, clock=datetime.now):
        self.parent, self.actions, self.clock = parent, dict(actions), clock
        self.state = DesktopState()
        self.history = [(at[:5] + at[-6:] if len(at) > 11 else at, name, result, tone) for at, name, result, tone in (self._call("history") or [])]
        self.last_files: list[Path] = []
        self.overwrite = False
        self._after_import = None
        self._prompt = None
        s = self.s = T.scale(parent)
        px = self.px = lambda n: round(n * s)
        self.frame = root = self._drop_frame(parent)
        root.pack(fill="both", expand=True)
        pad = px(14)

        head = T.Frame(root, bg=T.BG)
        head.pack(fill="x", padx=pad, pady=(px(10), 0))
        self._logo = T.logo(root, 40)
        T.Label(head, image=self._logo, bg=T.BG).pack(side="left")
        names = T.Frame(head, bg=T.BG)
        names.pack(side="left", padx=px(10))
        T.Label(names, text="TÂN THUẬN", bg=T.BG, fg=T.BRAND2, font=T.font(11, "bold")).pack(anchor="w")
        T.Label(names, text="Báo cáo tàu TDR", bg=T.BG, fg=T.QUIET, font=T.font(9)).pack(anchor="w")
        self.review = T.SoftButton(head, "Cần kiểm tra", lambda: self._call("open_review"))
        self.review.pack(side="right")

        row = T.Frame(root, bg=T.BG)
        row.pack(fill="x", padx=px(6), pady=(px(2), 0))
        self.pick = T.SoftButton(row, "Chọn tệp", self.choose_files, "main", width=104)
        self.pick.pack(side="left")
        self.folder = T.SoftButton(row, "Chọn thư mục", self.choose_folder)
        self.folder.pack(side="left")
        self.sw_again = T.Switch(row, "Nhập lại cả báo cáo đã nhập", self._set_overwrite)
        self.sw_again.pack(side="right", padx=(px(14), px(8)))
        self.sw_watch = T.Switch(row, "Tự nhận báo cáo mới", lambda on: self._call("toggle_watch", on))
        self.sw_watch.pack(side="right")

        # Fixed parts are packed from the bottom first, so a short window trims the list, never the commands.
        foot = T.Frame(root, bg=T.BG)
        foot.pack(side="bottom", fill="x", padx=px(6), pady=(0, px(4)))
        self.dash = T.SoftButton(foot, "Mở Web Dashboard", lambda: self._call("open_web_dashboard"), "main")
        self.dash.pack(side="left")
        for label, name in (("Mở Excel kết quả", "open_result_excel"), ("Mở Power BI", "open_powerbi"),
                            ("Thư mục kết quả", "open_output_folder")):
            if name in self.actions:
                T.SoftButton(foot, label, lambda n=name: self._call(n)).pack(side="left")
        self.settings = T.SoftButton(foot, "Cài đặt", lambda: self._call("open_settings"))
        self.settings.pack(side="right")

        self.notes = T.Label(root, bg=T.BG, fg=T.QUIET, font=T.font(9), anchor="w", justify="left")
        self.notes.pack(side="bottom", fill="x", padx=pad)

        self.ask_box = T.Frame(root, bg=T.WARNBG, highlightthickness=1, highlightbackground=T.WARNLINE)
        self.ask_text = T.Label(self.ask_box, bg=T.WARNBG, fg=T.WARN, font=T.font(10, "bold"), anchor="w", justify="left")
        self.ask_text.pack(side="left", fill="x", expand=True, padx=px(12), pady=px(6))
        self.ask_buttons = T.Frame(self.ask_box, bg=T.WARNBG)
        self.ask_buttons.pack(side="right", padx=px(2))

        self.card = T.Frame(root, bg=T.CARD, highlightthickness=1, highlightbackground=T.LINE)
        self.card.pack(fill="x", padx=pad, pady=(px(6), 0))
        self.bar = T.Frame(self.card, bg=T.EDGE, width=px(6))
        self.bar.pack(side="left", fill="y")
        body = T.Frame(self.card, bg=T.CARD)
        body.pack(side="left", fill="both", expand=True, padx=px(14), pady=px(10))
        self.title = T.Label(body, bg=T.CARD, fg=T.INK, font=T.font(14, "bold"), anchor="w", justify="left")
        self.title.pack(fill="x")
        self.lines = T.Label(body, bg=T.CARD, fg=T.INK, font=T.font(10), anchor="w", justify="left")
        self.lines.pack(fill="x")
        self.progress = T.Canvas(body, height=px(10), bg=T.SINK, highlightthickness=1, highlightbackground=T.EDGE)
        self.card_buttons = T.Frame(body, bg=T.CARD)
        self.watch_line = T.Label(body, bg=T.CARD, fg=T.GOOD, font=T.font(10, "bold"), anchor="w")
        body.bind("<Configure>", lambda e: [w.configure(wraplength=max(200, e.width - px(4)))
                                             for w in (self.title, self.lines)])

        box = T.Frame(root, bg=T.CARD, highlightthickness=1, highlightbackground=T.LINE)
        box.pack(fill="both", expand=True, padx=pad, pady=px(10))
        top = T.Frame(box, bg=T.HEAD)
        top.pack(fill="x")
        T.Label(top, text="Nhập gần đây", bg=T.HEAD, fg=T.INK, font=T.font(10, "bold")).pack(
            side="left", padx=px(12), pady=px(6))
        if "open_history" in self.actions:
            more = T.Label(top, text="Xem tất cả", bg=T.HEAD, fg=T.BRAND, cursor="hand2", font=T.font(10, "bold") + ("underline",))
            more.pack(side="right", padx=px(12))
            more.bind("<ButtonRelease-1>", lambda _: self._call("open_history"))
        T.Frame(box, bg=T.LINE, height=1).pack(fill="x")
        self.list = T.Frame(box, bg=T.CARD, height=px(60))
        self.list.pack(fill="both", expand=True)
        self.list.pack_propagate(False)  # extra rows are clipped, the window keeps its size
        self._draw_history()
        self.render(self.state)

    # ---- commands -------------------------------------------------------------------
    def _call(self, name, *args):
        action = self.actions.get(name)
        return action(*args) if action else None

    def _set_overwrite(self, on):
        self.overwrite = on
        self.sw_again.set(on=on)
        self._call("set_overwrite", on)

    def start(self, files):
        files = [Path(f) for f in files]
        if files:
            self.last_files = files
            self._call("start_processing", files)

    def choose_files(self):
        self.start(filedialog.askopenfilenames(parent=self.parent, title="Chọn báo cáo TDR",
                                               filetypes=[("Tệp Excel", "*.xlsx *.xls")]))

    def choose_folder(self):
        folder = filedialog.askdirectory(parent=self.parent, title="Chọn thư mục có báo cáo TDR", mustexist=True)
        if folder:
            self.take([folder])

    def take(self, paths):
        """Files and folders picked or dropped. A folder gives the Excel reports directly inside it."""
        files, empty = [], []
        for path in map(Path, paths):
            try:
                if path.is_dir():
                    found = report_files(path)
                    files += found
                    if not found:
                        empty.append(path.name)
                elif path.suffix.lower() in EXCEL and not path.name.startswith("~$"):
                    files.append(path)
            except OSError:
                empty.append(path.name)
        if files:
            self.clear_ask()
            self.start(files)
        elif empty:
            self.ask(f"Thư mục {empty[0]} không có tệp Excel nào. Chọn thư mục chứa trực tiếp các báo cáo.",
                     [("Đã hiểu", None, "plain")])
        else:
            self.ask("Chỉ nhận tệp Excel .xlsx hoặc .xls.", [("Đã hiểu", None, "plain")])

    def _drop_frame(self, parent):
        self.drop = False
        try:
            from tkinterdnd2 import DND_FILES, TkinterDnD

            TkinterDnD._require(parent.winfo_toplevel())
            frame = type("DropFrame", (T.Frame, TkinterDnD.DnDWrapper), {})(parent, bg=T.BG)
            frame.drop_target_register(DND_FILES)
            frame.dnd_bind("<<Drop>>", lambda e: self._busy() or self.take(frame.tk.splitlist(e.data)))
            self.drop = True
            return frame
        except Exception:  # no drag and drop on this machine: the buttons still work
            return T.Frame(parent, bg=T.BG)

    def _busy(self):
        return self.state.phase in (Phase.IMPORTING, Phase.MISSING_STORE)

    # ---- questions inside the window (B7, B8) --------------------------------------------
    def ask(self, text, options):
        """A question above the card instead of a dialog. options: [(label, callback or None, kind)]."""
        self.clear_ask()
        self._prompt = text
        # Three answers do not fit beside the question, so they go under it.
        below = len(options) > 2
        self.ask_text.configure(text=text, wraplength=self.px(740 if below else 430))
        self.ask_text.pack_configure(side="top" if below else "left")
        self.ask_buttons.pack_configure(side="top" if below else "right", anchor="w" if below else "center")
        for label, callback, kind in options:
            def run(callback=callback):
                self.clear_ask()
                if callback:
                    callback()
            T.SoftButton(self.ask_buttons, label, run, kind).pack(side="left")
        if self.state.phase == Phase.REVIEW:
            self.card_buttons.pack_forget()
        self.ask_box.pack(fill="x", padx=self.px(14), pady=(self.px(6), 0), before=self.card)

    def clear_ask(self):
        self._prompt = None
        for child in self.ask_buttons.winfo_children():
            child.destroy()
        self.ask_box.pack_forget()
        if self.state.phase == Phase.REVIEW and hasattr(self, "card_buttons"):
            self.render(self.state)

    def request_close(self, schedule_on, has_tray, hide, quit):
        """Call from WM_DELETE_WINDOW. Returns the plan that was followed."""
        plan = close_plan(self.state, schedule_on, has_tray)
        if plan == "wait":
            self._after_import = hide if has_tray and (self.state.watching or schedule_on) else quit
            self.ask("Đang ghi báo cáo. Ứng dụng sẽ đóng ngay khi nhập xong, không mất tệp nào.",
                     [("Ở lại", lambda: setattr(self, "_after_import", None), "plain")])
        else:
            (hide if plan == "hide" else quit)()
        return plan

    # ---- drawing ---------------------------------------------------------------------
    def render(self, state: DesktopState):
        previous, self.state = self.state, state
        if previous.phase == Phase.IMPORTING and state.phase != Phase.IMPORTING:
            self.history[:0] = history_rows(state, f"{self.clock():%d/%m %H:%M}")
            del self.history[60:]
            self._draw_history()
            if self._after_import:
                done, self._after_import = self._after_import, None
                self.clear_ask()
                self.parent.after(0, done)
        busy = state.phase == Phase.IMPORTING
        stopped = busy or state.phase == Phase.MISSING_STORE
        for button in (self.pick, self.folder):
            button.set(enabled=not stopped)
        self.settings.set(enabled=not busy)
        self.sw_watch.set(on=state.watching, enabled=not stopped)
        self.sw_again.set(enabled=not stopped)
        n = state.review_total
        self.review.set(text=f"Cần kiểm tra ({n})" if n else "Cần kiểm tra", kind="warn" if n else "plain",
                        enabled=not busy)

        c = card(state, drop=self.drop, can_retry=bool(self.last_files) and state.source in ("", "manual"),
                 can_cancel="cancel_retry" in self.actions)
        tone = {"ok": T.GOOD, "warn": T.WARN, "bad": T.BAD}.get(c["kind"], T.INK)
        self.bar.configure(bg={"ok": T.GOOD, "warn": T.WARNLINE, "bad": T.BAD}.get(c["kind"], T.EDGE))
        self.title.configure(text=c["title"], fg=tone)
        self.lines.configure(text="\n".join(c["lines"]))
        for widget in (self.progress, self.card_buttons, self.watch_line):
            widget.pack_forget()
        if c["progress"] is not None:
            self.progress.pack(fill="x", pady=(self.px(8), 0))
            self.progress.update_idletasks()
            self.progress.delete("all")
            self.progress.create_rectangle(0, 0, self.progress.winfo_width() * c["progress"] / 100,
                                           self.px(12), fill=T.BRAND, width=0)
        for child in self.card_buttons.winfo_children():
            child.destroy()
        for i, (label, name) in enumerate(c["buttons"]):
            command = (lambda: self.start(self.last_files)) if name == "retry" else (lambda n=name: self._call(n))
            T.SoftButton(self.card_buttons, label, command, "main" if i == 0 and name != "cancel_retry" else "plain").pack(side="left")
        if c["buttons"] and not (self._prompt and state.phase == Phase.REVIEW):
            self.card_buttons.pack(fill="x", pady=(self.px(4), 0))
        if state.watching and not state.folder_missing:
            self.watch_line.configure(text="●  Đang tự nhận báo cáo mới từ thư mục data_input")
            self.watch_line.pack(fill="x", pady=(self.px(6), 0))

        notes = [state.formula_notice, state.dashboard_notice, state.mail_notice, state.settings_notice,
                 next_run_text(self._call("next_run"), self.clock())]
        self.notes.configure(text="   ·   ".join(x for x in notes if x), fg=T.WARN if state.formula_notice else T.QUIET,
                             wraplength=self.px(760))

    def _draw_history(self):
        for child in self.list.winfo_children():
            child.destroy()
        if not self.history:
            T.Label(self.list, text="Chưa có lần nhập nào trong phiên này.", bg=T.CARD, fg=T.QUIET,
                     font=T.font(10)).pack(anchor="w", padx=self.px(12), pady=self.px(8))
            return
        tones = {"ok": T.GOOD, "warn": T.WARN}
        for at, what, result, tone in self.history[:30]:
            row = T.Frame(self.list, bg=T.CARD)
            row.pack(fill="x")
            T.Label(row, text=at, bg=T.CARD, fg=T.QUIET, font=T.font(10), width=11, anchor="w").pack(
                side="left", padx=(self.px(12), 0), pady=self.px(4))
            T.Label(row, text=result, bg=T.CARD, fg=tones.get(tone, T.QUIET), font=T.font(10, "bold")).pack(
                side="right", padx=self.px(12))
            T.Label(row, text=what, bg=T.CARD, fg=T.INK, font=T.font(10, "bold"), anchor="w").pack(
                side="left", fill="x", expand=True)
            T.Frame(self.list, bg="#edf0f6", height=1).pack(fill="x")


def mount(parent, actions, **options) -> MainView:
    """actions: mapping name -> callable. Needed: start_processing(list[Path]), open_review, open_web_dashboard,
    open_settings, toggle_watch(bool), set_overwrite(bool). Optional, the control is hidden without them:
    open_output_folder, open_powerbi, open_result_excel, open_history, cancel_retry, next_run() -> datetime | None,
    history() -> [(time, what, result, tone)]."""
    return MainView(parent, actions, **options)
