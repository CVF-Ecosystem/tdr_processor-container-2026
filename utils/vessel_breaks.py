"""Reconcile the vessel's two Break Time columns against the working window."""
import re
from math import isfinite
from datetime import datetime, time, timedelta
from typing import Iterable

# Total stop is reported in spreadsheet hours. Match within three minutes.
TOLERANCE_HOURS = 0.05


def _hours(intervals: Iterable[tuple[datetime, datetime]]) -> float:
    """Length of the union, counting a stop on both sides of the form once."""
    total = timedelta()
    end = None
    for start, stop in sorted(intervals):
        if end is None or start > end:
            total += stop - start
        elif stop > end:
            total += stop - end
        end = max(end, stop) if end else stop
    return total.total_seconds() / 3600


def _wait_reason(raw) -> str:
    # Read only the remark on the actual stop, never the legend beneath the table.
    note = " ".join(str(raw or "").casefold().split())
    if re.search(r"(?:đi|tàu|rời cầu để) sửa chữa|vessel repairs?\b", note):
        return "Đi sửa chữa"
    if ("rời cầu" in note or "cảng khác" in note
            or re.search(r"tàu\b.*\bra\b.*\bquay\b.*\bxuất tiếp\b", note)):
        return "Rời cầu rồi quay lại"
    if "chờ kế hoạch xuất" in note:
        return "Chờ kế hoạch xuất"
    if (re.search(r"^\(?m\)?(?:\W|$)", note) or "waiting for cargo" in note
            or re.search(r"chờ\b.*\bhàng\b", note)):
        return "Chờ hàng"
    return ""


def validate_net(info):
    """Validate the effective total after any justified clipping and de-duplication."""
    gross = info.get("Gross Working (hrs)", 0)
    hours = info["Break Time (hrs)"]
    raw = [info.get(key, 0) for key in ("Break Dis (hrs)", "Break Load (hrs)")]
    error = ""
    if any(not isfinite(value) or value < 0 for value in [hours, *raw]):
        error = "Tổng giờ ngưng không hợp lệ hoặc âm. Kiểm tra giờ bắt đầu và kết thúc từng lần ngưng."
    elif not isfinite(gross) or hours > gross:
        error = "Giờ ngưng vượt giờ Gross. Kiểm tra bảng Break Time."
    elif gross > 0 and hours == gross:
        error = "Giờ ngưng bằng giờ Gross. Chưa có giờ Net để tính năng suất."
    if error:
        info["Break Check"] = error
        info["Net Working (hrs)"] = None
        info["Vessel Moves/Net Hour"] = None
        info["Break Time (hrs)"] = None
    return not error


def reconcile_breaks(info, first, last, entries):
    _reconcile_breaks(info, first, last, entries)
    validate_net(info)


def _place_clock(value, first, last):
    """Accept a date-free clock only once within the working window."""
    if not isinstance(value, time):
        return value
    candidate = datetime.combine(first.date(), value)
    if candidate < first:
        candidate += timedelta(days=1)
    if candidate <= last and last - candidate < timedelta(days=1):
        return candidate
    return None


def _reconcile_breaks(info, first, last, entries):
    """Use validated From–To intervals or retain Total stop with an explanation.

    entries is None if there is no table total. Retain the two source subtotals
    unchanged for reconciliation. Never alter ATB, ATD or port stay.
    """
    form = round(info["Break Dis (hrs)"] + info["Break Load (hrs)"], 2)
    info.update({
        "Break Time (hrs)": form,
        "Net Working (hrs)": round(max(0, info["Gross Working (hrs)"] - form), 2),
        "Break Check": "",
        "Wait (hrs)": 0.0,
        "Wait Reason": "",
    })
    if entries is None:
        info["Break Check"] = "Chưa đọc được tổng giờ ngưng làm hàng."
        return
    if not isinstance(first, datetime) or not isinstance(last, datetime) or last <= first:
        info["Break Check"] = "Cần kiểm tra mốc bắt đầu và kết thúc làm hàng."
        return

    stops, waits = [], {}
    recorded = timedelta()
    for start, stop, remark in entries:
        start = _place_clock(start, first, last)
        stop = _place_clock(stop, first, last)
        if not isinstance(start, datetime) or not isinstance(stop, datetime) or stop < start:
            info["Break Check"] = "Kiểm tra giờ bắt đầu và kết thúc từng lần ngưng làm hàng."
            return
        recorded += stop - start
        a, b = max(first, start), min(last, stop)
        if a < b:
            stops.append((a, b))
            reason = _wait_reason(remark)
            if reason:
                waits.setdefault(reason, []).append((a, b))

    raw = recorded.total_seconds() / 3600
    mismatch = (not entries and form > 0) or abs(raw - form) > TOLERANCE_HOURS
    # A reason can be supported even if an extra, unexplained stop does
    # not reconcile. Never count more waiting than the accepted total.
    if mismatch:
        supported = [reason for reason, spans in waits.items()
                     if abs(_hours(spans) - form) <= TOLERANCE_HOURS]
        if len(supported) == 1 and form > 0:
            info["Wait (hrs)"] = form
            info["Wait Reason"] = supported[0]
        info["Break Check"] = (
            "Các khoảng ngưng làm hàng không khớp tổng giờ trên báo cáo."
        )
        return
    info["Wait (hrs)"] = round(_hours(span for group in waits.values() for span in group), 2)
    info["Wait Reason"] = ", ".join(waits)
    effective = _hours(stops)
    # Preserve original rounding on unchanged clocks. Only clipping or a
    # duplicated span changes the existing reported duration.
    if effective < raw:
        # Compute both from full precision, not rounded component hours.
        info["Break Time (hrs)"] = round(effective, 2)
        info["Net Working (hrs)"] = round(max(0, (last - first).total_seconds()/3600 - effective), 2)


def valid_net_series(frame):
    """Mask impossible hours, including values persisted by previous releases."""
    import pandas as pd

    def column(name):
        return pd.to_numeric(frame[name], errors="coerce")

    net = column("Net Working (hrs)")
    valid = net.gt(0) & net.lt(float("inf"))
    if "Gross Working (hrs)" in frame:
        gross = column("Gross Working (hrs)")
        valid &= gross.isna() | net.le(gross)
    for name in ("Break time (hrs)", "Break Time (hrs)"):
        if name in frame:
            stop = column(name)
            valid &= stop.isna() | stop.ge(0)
            if "Gross Working (hrs)" in frame:
                valid &= gross.isna() | stop.isna() | stop.lt(gross)
    return net.where(valid)
