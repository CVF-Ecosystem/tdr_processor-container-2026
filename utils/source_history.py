"""Validate pre-fingerprint source files against existing reports without rewriting them."""

import csv
import math
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time
from numbers import Real

import openpyxl
import pandas as pd

import config
from utils.output_store import DATABASE, REPORTS
from utils.sqlite_uri import sqlite_uri

# Results of a calculation, not facts read from the form. A report stored under an
# earlier formula holds other values here, or lacks the column, so they can neither
# prove nor disprove that the source is the same. Vessel net hours are not listed:
# they are the only stored trace of the reported break total (see earlier_net).
CALCULATED = {
    "Formula Version", "Break Check", "Break time (hrs)", "Wait (hrs)", "Wait Reason",
    "QC Check", "Excluded (hrs)", "Net working (hrs)", "Net moves/h", "Total Stop Time (hrs)",
    "Vessel Moves/Net Hour",
}


def _value(value):
    if value is None or pd.isna(value):
        return ""
    if isinstance(value, (datetime, date, time)):
        value = str(value)
    # Excel promotes a date-only cell to a midnight datetime on read.
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2} 00:00:00", value):
        return value[:10]
    # Excel stores 15 significant digits. Preserve literal codes such as 001.
    if isinstance(value, Real) or (
        isinstance(value, str) and re.fullmatch(r"-?(?:0|[1-9]\d*)\.\d+(?:[Ee][-+]?\d+)?", value)
    ):
        number = float(value)
        if math.isfinite(number):
            return format(number, ".15g") if number else "0"
    return str(value)


def _hours(value):
    """Earlier formulas stored crane hours with two decimals."""
    text = _value(value)
    try:
        return format(round(float(text), 2), ".15g")
    except ValueError:
        return text


def _row(columns, values, *, wide=False, outdated=False):
    # An optional column introduced by another batch can be blank in older rows.
    labels = {"Filename", "Voyage", "Vessel Name", "QC No.", "Operator", "Port", "Berth"}
    cells = (
        (key, value if key in labels and isinstance(value, str)
         else _hours(value) if outdated and key == "Gross working (hrs)" else _value(value))
        for key, value in zip(columns, values) if not (outdated and key in CALCULATED)
    )
    # A container category present only in a different source creates a zero-filled
    # pivot column in batch exports. The single-file pivot omits that category.
    return tuple(sorted(
        (key, value) for key, value in cells
        if key != "TDR Status" and value != "" and not (wide and value == "0" and re.search(r"_(20|40|45)$", key))
    ))


# What a user choosing between two reports of one voyage has to see, in reading order.
_SHOWN = (
    # Another berthing time may mean another call, so it comes first.
    ("vessel_summary", "Tàu", (), {
        "ATB": "ATB", "Net Working (hrs)": "Giờ Net", "Gross Working (hrs)": "Giờ Gross", "Grand Total Conts": "Tổng container",
        "Grand Total TEUs": "Tổng TEU", "Operator": "Hãng khai thác", "Berth": "Cầu bến", "ETB": "ETB",
        "ETD": "ETD", "ATD": "ATD", "Gangway Secured": "Bắc xong cầu thang", "Commenced Discharge": "Bắt đầu dỡ",
        "Commenced Loading": "Bắt đầu xếp", "Completed Discharge": "Kết thúc dỡ", "Completed Loading": "Kết thúc xếp"}),
    ("qc_productivity", "Cẩu", ("QC No.",), {
        "Start Time": "Bắt đầu", "End Time": "Kết thúc", "Gross working (hrs)": "Giờ Gross",
        "Delay times (hrs)": "Giờ ngưng", "Discharge Conts": "Container dỡ", "Load Conts": "Container xếp",
        "Shifting Conts": "Container đảo", "Total Conts": "Tổng container"}),
    ("delay_details", "Ngưng", ("QC No.", "Stop Category", "From Time"), {
        "To Time": "Đến", "Duration (hrs)": "Số giờ", "Error Code": "Mã lỗi", "Error Type": "Loại lỗi",
        "Remark": "Ghi chú"}),
    ("container_details_long", "Container", ("OperationType", "Port", "ContainerCategory", "ContainerSize"), {
        "Quantity": "Số lượng"}),
)


def _shown(value):
    if not value:
        return "(trống)"
    if re.fullmatch(r"-?\d+(?:\.\d+)?(?:[Ee][-+]?\d+)?", value):
        return format(round(float(value), 2), ".15g").replace(".", ",")
    if re.fullmatch(r"\d{2}:\d{2}:00", value):
        return value[:5]
    try:
        return datetime.fromisoformat(value).strftime("%d/%m/%Y %H:%M") if re.match(r"\d{4}-\d{2}-", value) else value
    except ValueError:
        return value


def revision_differences(conn, alias, frames):
    """Name each figure of the stored report that the other Excel reads differently."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    incoming = {table: frames[book][0] for book, _, table in REPORTS if book in frames}
    lines = []
    for table, title, keys, labels in _SHOWN:
        def facts(columns, rows):
            rows = (dict(_row(columns, row)) for row in rows)
            return Counter((tuple(row.get(key, "") for key in keys), tuple(
                _hours(row.get(name, "")) if name.endswith("(hrs)") else row.get(name, "") for name in labels))
                for row in rows)

        before = Counter()
        if table in tables:
            stored = conn.execute(f'SELECT * FROM "{table}" WHERE Filename=?', (alias,))  # nosec B608 - fixed names
            before = facts([c[0] for c in stored.description], [tuple(row) for row in stored])
        frame = incoming.get(table)
        after = facts(frame.columns, frame.itertuples(index=False, name=None)) if frame is not None else Counter()
        old, new = defaultdict(list), defaultdict(list)
        for side, rows in ((old, before - after), (new, after - before)):
            for key, values in rows.elements():
                side[key].append(values)
        for key in dict.fromkeys([*old, *new]):
            name = " · ".join([title, *(_shown(part) for part in key if part)])
            if len(old[key]) == len(new[key]) == 1:
                lines += [f"{name} · {label} · Đang dùng {_shown(was)} · Excel mới {_shown(now)}"
                          for label, was, now in zip(labels.values(), old[key][0], new[key][0]) if was != now]
                continue
            for where, rows in (("Chỉ có ở bản đang dùng", old[key]), ("Chỉ có ở Excel mới", new[key])):
                lines += [f"{name} · {where} · " + ", ".join(
                    f"{label} {_shown(value)}" for label, value in zip(labels.values(), row) if value) for row in rows]
    return lines or ["Giờ, container, cẩu và ngưng của hai bản giống nhau. Xem lý do bên dưới."]


def _index(columns, rows, names, wide, outdated):
    position = columns.index("Filename")
    result = defaultdict(Counter)
    for row in rows:
        if row[position] in names:
            key = _row(columns, row, wide=wide, outdated=row[position] in outdated)
            result[row[position]][key] += 1
    return result


def read_legacy_rows(root, names, outdated=()):
    """Read only once per batch. Keep multiplicity, ignore row and column order."""
    reports = {}
    uri = sqlite_uri(root / DATABASE, "?mode=ro&immutable=1")
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for book, sheet, table in REPORTS:
            wide = book == config.CONTAINER_MASTER_WIDE_FILE
            path = root / "data_excel" / book
            if not path.exists():
                continue
            with closing(openpyxl.load_workbook(path, read_only=True, data_only=True)) as wb:
                rows = wb[sheet].values
                sources = [_index(next(rows), rows, names, wide, outdated)]
            with (root / "data_csv" / (table + ".csv")).open(encoding="utf-8-sig", newline="") as text:
                reader = csv.reader(text)
                sources.append(_index(next(reader), reader, names, wide, outdated))
            related = [table]
            if table == "delay_details" and "delay_events" in tables:
                related.append("delay_events")
            for name in related:
                # Only names from the fixed report list above are used as identifiers.
                cursor = conn.execute(f'SELECT * FROM "{name}"')  # nosec B608
                columns = [c[0] for c in cursor.description]
                sources.append(_index(columns, cursor, names, wide, outdated))
            reports[book] = sources
    return reports


def earlier_net(info):
    """Vessel net hours as releases without a formula version calculated them."""
    stops = round(info.get("Earlier Break (hrs)", 0.0), 2)
    return round(max(0, info.get("Gross Working (hrs)", 0.0) - stops), 2)


def matches_legacy(name, frames, reports, outdated=(), net=None):
    """Every fact must agree in Excel, CSV and SQLite.

    Calculated values are compared only for a report stored under the current formula.
    For an outdated one, net replaces the vessel net hours by their earlier calculation.
    """
    for book, (frame, _, _) in frames.items():
        if name in outdated and "Net Working (hrs)" in frame:
            frame = frame.assign(**{"Net Working (hrs)": net})
        wide = book == config.CONTAINER_MASTER_WIDE_FILE
        expected = Counter(
            _row(frame.columns, row, wide=wide, outdated=name in outdated)
            for row in frame.itertuples(index=False, name=None)
        )
        if book not in reports:
            if expected:
                return False
        elif any(rows.get(name, {}) != expected for rows in reports[book]):
            return False
    return True
