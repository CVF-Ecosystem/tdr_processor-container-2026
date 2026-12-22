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


def _row(columns, values, *, wide=False):
    # An optional column introduced by another batch can be blank in older rows.
    labels = {"Filename", "Voyage", "Vessel Name", "QC No.", "Operator", "Port", "Berth"}
    cells = (
        (key, value if key in labels and isinstance(value, str) else _value(value))
        for key, value in zip(columns, values)
    )
    # A container category present only in a different source creates a zero-filled
    # pivot column in batch exports. The single-file pivot omits that category.
    return tuple(sorted(
        (key, value) for key, value in cells
        if key != "TDR Status" and value != "" and not (wide and value == "0" and re.search(r"_(20|40|45)$", key))
    ))


def _index(columns, rows, names, wide):
    position = columns.index("Filename")
    result = defaultdict(Counter)
    for row in rows:
        if row[position] in names:
            result[row[position]][_row(columns, row, wide=wide)] += 1
    return result


def read_legacy_rows(root, names):
    """Read only once per batch. Keep multiplicity, ignore row and column order."""
    reports = {}
    uri = (root / DATABASE).as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for book, sheet, table in REPORTS:
            wide = book == config.CONTAINER_MASTER_WIDE_FILE
            path = root / "data_excel" / book
            if not path.exists():
                continue
            with closing(openpyxl.load_workbook(path, read_only=True, data_only=True)) as wb:
                rows = wb[sheet].values
                sources = [_index(next(rows), rows, names, wide)]
            with (root / "data_csv" / (table + ".csv")).open(encoding="utf-8-sig", newline="") as text:
                reader = csv.reader(text)
                sources.append(_index(next(reader), reader, names, wide))
            related = [table]
            if table == "delay_details" and "delay_events" in tables:
                related.append("delay_events")
            for name in related:
                # Only names from the fixed report list above are used as identifiers.
                cursor = conn.execute(f'SELECT * FROM "{name}"')
                sources.append(_index([c[0] for c in cursor.description], cursor, names, wide))
            reports[book] = sources
    return reports


def matches_legacy(name, frames, reports):
    for book, (frame, _, _) in frames.items():
        wide = book == config.CONTAINER_MASTER_WIDE_FILE
        expected = Counter(
            _row(frame.columns, row, wide=wide) for row in frame.itertuples(index=False, name=None)
        )
        if book not in reports:
            if expected:
                return False
        elif any(rows.get(name, {}) != expected for rows in reports[book]):
            return False
    return True
