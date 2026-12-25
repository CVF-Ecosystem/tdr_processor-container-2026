"""See the new window with made-up data: python -m desktop_ui.demo [case]. Nothing is imported or saved."""
from __future__ import annotations

import sys
import tkinter as tk
from dataclasses import replace
from datetime import datetime, timedelta

from utils.desktop_state import DesktopState, Phase, Report

from . import mount, open_settings
from .theme import apply_identity

ONE = Report("TDR DEMO SILVER COAST 2629S.xlsx", "DEMO SILVER COAST", "2629S", report_id="1")
BAD = Report("TDR DEMO NORTHERN LIGHT 2628N.xlsx", reason="Thiếu thông tin bắt buộc ATD")
HISTORY = [("21/07 15:12", "DEMO MORNING TIDE · 2629N", "Đã nhập", "ok"),
           ("19/07 09:12", "DEMO GREEN ISLAND · 2629S", "Đã nhập", "ok"),
           ("18/07 16:12", "TDR DEMO NORTHERN LIGHT 2628N.xlsx", "Cần kiểm tra", "warn"),
           ("18/07 10:40", "2 tệp đã nhập trước đó", "Không đổi", ""),
           ("17/07 08:05", "DEMO WHITE PEARL · 2628S", "Đã nhập", "ok")]
BASE = DesktopState(review_total=1)
CASES = {
    "san-sang": BASE,
    "dang-nhap": replace(BASE, phase=Phase.IMPORTING, source="manual", progress=60),
    "xong": replace(BASE, phase=Phase.IMPORTED, processed=1, reports=(ONE,)),
    "khong-doi": replace(BASE, phase=Phase.UNCHANGED, unchanged=1),
    "can-kiem-tra": replace(BASE, phase=Phase.REVIEW, processed=2, review_total=2, issues=(BAD,),
                            reports=(ONE, Report("b.xlsx", "DEMO JADE", "2628N"))),
    "cho-excel": replace(BASE, phase=Phase.WAIT_EXCEL, watching=True, retrying=True),
    "tu-nhan": replace(BASE, phase=Phase.IMPORTED, processed=1, reports=(ONE,), watching=True, source="watch"),
    "mat-thu-muc": replace(BASE, phase=Phase.MISSING_FOLDER, watching=True, folder_missing=True,
                           message="Không thấy thư mục data_input."),
    "mat-kho": replace(BASE, phase=Phase.MISSING_STORE, review_total=None, message=(
        "Không thấy kho đã dùng. Khôi phục nguyên thư mục outputs của bản cũ cạnh ứng dụng, rồi mở lại ứng dụng.")),
    "tinh-cu": replace(BASE, formula_notice="3 chuyến tính theo cách cũ. Chọn lại các tệp Excel gốc để tính lại."),
}


def build(case="san-sang", root=None):
    import ttkbootstrap as ttkb

    root = root or ttkb.Window(themename="litera")
    apply_identity(root)
    s = root.winfo_fpixels("1i") / 96
    root.geometry(f"{round(820 * s)}x{round(600 * s)}")
    root.minsize(round(760 * s), round(460 * s))
    state = [CASES[case]]
    values = dict(schedule_enabled=tk.BooleanVar(root, True), schedule_time=tk.StringVar(root, "08:00"),
                  email_enabled=tk.BooleanVar(root, True), recipient_email=tk.StringVar(root, "demo@example.com"),
                  smtp_server=tk.StringVar(root, "smtp.example.com"), smtp_port=tk.StringVar(root, "587"),
                  smtp_user=tk.StringVar(root, "demo@example.com"), smtp_pass=tk.StringVar(root, ""))

    def show(new):
        state[0] = new
        view.render(new)

    def fake_import(files):
        show(state[0].begin("manual"))
        root.after(900, lambda: show(replace(state[0], progress=60)))
        root.after(1800, lambda: show(state[0].finish(dict(processed_count=1, review_count=1, reports=[
            dict(filename=files[0].name, vessel="DEMO SILVER COAST", voyage="2629S")]))))

    def settings():
        box = open_settings(root, values, dict(save=lambda: box.close(), test_mail=lambda: box.show_error(
            "Bản xem thử không gửi thư."), clear_credentials=lambda: None), credentials_saved=True)
        root.settings = box

    actions = dict(start_processing=fake_import, open_review=lambda: None, open_settings=settings,
                   open_web_dashboard=lambda: show(replace(state[0], dashboard_notice="Web Dashboard đang chạy.")),
                   toggle_watch=lambda on: show(replace(state[0], watching=on)), set_overwrite=lambda on: None,
                   open_output_folder=lambda: None, open_powerbi=lambda: None, open_result_excel=lambda: None,
                   open_history=lambda: None, cancel_retry=lambda: show(BASE), history=lambda: HISTORY,
                   next_run=lambda: datetime.now().replace(hour=8, minute=0) + timedelta(days=1))
    view = mount(root, actions)
    view.render(state[0])
    root.protocol("WM_DELETE_WINDOW", lambda: view.request_close(True, False, root.withdraw, root.destroy))
    return root, view


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "san-sang")[0].mainloop()
