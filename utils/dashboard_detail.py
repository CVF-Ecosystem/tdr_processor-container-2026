"""Capture workbook-only details before the import closes Excel.

The dashboard never reopens source files. These records do not alter ship Net.
"""
from datetime import datetime
import json
import re
from unicodedata import normalize

from utils.qc_times import _CODES, _legend_d
from utils.vessel_breaks import _place_clock


_WORDS = (
    (2, "Đi sửa chữa", r"sửa chữa|vessel repair"),
    (2, "Rời cầu rồi quay lại", r"xong ra .*quay (?:lại|vào)|rời cầu.*quay"),
    (3, "Thời tiết xấu", r"\bmưa|bad weather|thời tiết"),
    (2, "Chờ kế hoạch xuất", r"chờ kế hoạch xuất"),
    (2, "Chờ hàng", r"chờ\b.*\bhàng\b|waiting for cargo"),
    (1, "Sự cố cẩu QC", r"cẩu\b.*\bhư\b|hư\b.*\bcẩu\b"),
)


def _legend(ws):
    result, group = {}, None
    for (cell,) in ws.iter_rows(min_col=2, max_col=2, values_only=True):
        if not isinstance(cell, str):
            continue
        text = cell.strip().casefold()
        if m := re.match(r"stop\s*([123])\s*\(", text):
            group = int(m[1])
        if group:
            for code in re.findall(r"\(\s*([a-z])\s*\)", text):
                result.setdefault(code, group)
    return result


def _reason(text, legend, ws):
    note = " ".join(normalize("NFC", text).casefold().split())
    match = re.match(r"^\(?\s*([a-z])\s*(?:\)|\(|[\s.:/,\-]|$)", note)
    if match and match[1] in legend:
        code = match[1]
        return legend[code], _legend_d(ws) if code == "d" else _CODES.get(code, f"Mã {code}"), "code"
    for group, label, pattern in _WORDS:
        if re.search(pattern, note):
            return group, label, "text"
    return None, " ".join(text.split())[:80] if len(note) > 1 else "", ""


def _infer_group(delays, start, end):
    # A crane log is secondary evidence only if one group alone covers >=90%.
    groups = set()
    covered = False
    for row in delays:
        a, b = row.get("From Time"), row.get("To Time")
        m = re.fullmatch(r"Stop\s*-?\s*([123])", str(row.get("Stop Category")), re.I)
        if m and isinstance(a, datetime) and isinstance(b, datetime):
            overlap = min(end, b) - max(start, a)
            if overlap.total_seconds() > 0:
                groups.add(int(m[1]))
                covered |= overlap >= (end - start) * .9
    return groups.pop() if covered and len(groups) == 1 else None


def ship_stops(ws, form, delays):
    if form is None:
        return None
    first, last, entries = form
    if not isinstance(first, datetime) or not isinstance(last, datetime) or first >= last:
        return None
    legend = _legend(ws)
    result, seen = [], {}
    for side, a, b, note in entries:
        start, end = _place_clock(a, first, last), _place_clock(b, first, last)
        group, kind, basis = _reason(note, legend, ws)
        valid = isinstance(start, datetime) and isinstance(end, datetime) and end > start
        if valid and group is None:
            group = _infer_group(delays, start, end)
            if group:
                basis = "crane"
        item = dict(side=side, group=group, kind=kind, basis=basis, hours=None, outside=0)
        for key, stamp in (("from", start), ("to", end)):
            item[key] = stamp.isoformat() if isinstance(stamp, datetime) else None
        if valid:
            pair = (start, end)
            if pair in seen:
                twin = seen[pair]
                if twin["basis"] in ("", "crane") and basis in ("text", "code"):
                    twin.update(group=group, basis=basis, kind=kind)
                if twin["side"] != side:
                    twin["side"] = "both"
                continue
            seen[pair] = item
        result.append(item)

    # Charge each second once, excluding any portion outside working hours.
    cursor = first
    for (a, b), item in sorted(seen.items()):
        end = min(b, last)
        inside = max(0, (end - max(first, a)).total_seconds())
        item["outside"] = ((b - a).total_seconds() - inside) / 3600
        item["hours"] = max(0, (end - max(cursor, a)).total_seconds()) / 3600
        cursor = max(cursor, end)
    return result


def make_detail(extractor, rows, stops, delays):
    form = getattr(extractor, "ship_breaks", None)
    breaks = ship_stops(extractor.worksheet, form, delays) if form else None
    return json.dumps(dict(qc=rows, delays=stops, breaks=breaks,
                           qcIssue="" if rows else getattr(extractor, "qc_issue", "unread")),
                      ensure_ascii=False, allow_nan=False)
