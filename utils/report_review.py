"""TDR checks that need a human decision, separate from corrupt/missing inputs."""
from datetime import timedelta
import re

import pandas as pd


def _stamp(row, name):
    value = pd.to_datetime(row.get(name), errors="coerce")
    if pd.isna(value):
        return None
    return value.tz_localize(None) if value.tzinfo else value


def date_checks(row):
    atb, atd, gangway = (_stamp(row, k) for k in ("ATB", "ATD", "Gangway Secured"))
    issues = []

    def pair(label, a, other, b, reason):
        issues.append(f"{label} {a:%d/%m/%Y %H:%M} và {other} {b:%d/%m/%Y %H:%M} {reason}.")

    starts, ends = [], []
    for op, label in (("Discharge", "dỡ"), ("Loading", "xếp")):
        a, b = _stamp(row, "Commenced " + op), _stamp(row, "Completed " + op)
        if a is not None:
            starts.append((a, "bắt đầu " + label))
        if b is not None:
            ends.append((b, "kết thúc " + label))
        if a is not None and b is not None and b < a:
            pair("Bắt đầu " + label, a, "kết thúc " + label, b, "bị đảo thứ tự")
    chain = [(atb, "ATB"), (gangway, "Gangway")]
    if starts:
        first, label = min(starts)
        chain.append((first, label))
        if atb is not None and first - atb > timedelta(days=7):
            pair("ATB", atb, label, first, "cách nhau hơn 7 ngày")
    if ends:
        last, label = max(ends)
        chain.append((last, label))
        if atd is not None and atd - last > timedelta(days=7):
            pair(label.capitalize(), last, "ATD", atd, "cách nhau hơn 7 ngày")
    chain.append((atd, "ATD"))
    chain = [(t, k) for t, k in chain if t is not None]
    for (a, name), (b, other) in zip(chain, chain[1:]):
        if b < a:
            pair(name[0].upper() + name[1:], a, other, b, "bị đảo thứ tự")
    for planned, actual, b in (("ETB", "ATB", atb), ("ETD", "ATD", atd)):
        a = _stamp(row, planned)
        if a is not None and b is not None and abs(a - b) > timedelta(days=30):
            pair(planned, a, actual, b, "lệch hơn 30 ngày")
    return list(dict.fromkeys(issues))


def review_reasons(info, qc_rows, source_name):
    issues = date_checks(info)
    marker = re.search(r"(?<![^\W_])(DEMO|TEST)(?![^\W_])", str(source_name or ""), re.I)
    if marker:
        issues.append(f"Tên tàu có chữ {marker[0].upper()}. Kiểm tra đây có phải báo cáo thử.")
    qc_count = sum(int(x.get("Total Conts") or 0) for x in qc_rows)
    if not info.get("Grand Total Conts") and qc_count > 0:
        issues.append(f"Tổng container trống hoặc bằng 0 trong khi bảng QC có {qc_count} container.")
    return issues
