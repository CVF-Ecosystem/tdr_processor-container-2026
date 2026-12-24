"""Quick reading of the plain sheets this application writes itself.

Every shape not produced by our own writer raises, so the caller goes back to the full reader.
"""
from __future__ import annotations

from collections import Counter
from contextlib import closing
from xml.etree import ElementTree

from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import from_excel

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_IS, _T, _V = _NS + "is", _NS + "t", _NS + "v"


def _rows(ws):
    """Rows of a read-only openpyxl sheet. A damaged file or part does not parse."""
    with closing(ws._get_source()) as source:
        rows = list(ElementTree.parse(source).getroot().find(_NS + "sheetData"))
    if len(rows) != ws.max_row or any(row.get("r") != str(n) for n, row in enumerate(rows, 1)):
        raise ValueError(len(rows))
    return rows


def _text(cell):
    (inline,) = cell
    (text,) = inline
    if cell.get("t") != "inlineStr" or inline.tag != _IS or text.tag != _T:
        raise ValueError(cell.get("r"))
    value = text.text or ""
    if value and not value.strip():
        raise ValueError(cell.get("r"))
    return value


def _name(cell, ref):
    value = _text(cell)
    if cell.get("r") != ref or not value:
        raise ValueError(ref)
    return value


def _header(row):
    return [_name(cell, f"{get_column_letter(i)}1") for i, cell in enumerate(row, 1)]


def sheet_values(ws):
    """The same cell values pandas takes from openpyxl, blank cells as an empty string."""
    rows = _rows(ws)
    header = _header(rows[0])
    book = ws.parent
    columns = {get_column_letter(i + 1): i for i in range(len(header))}
    data = [header]
    for n, row in enumerate(rows[1:], 2):
        number = str(n)
        values = [""] * len(header)
        previous = -1
        for cell in row:
            ref = cell.get("r")
            column = columns[ref.removesuffix(number)]
            if column <= previous:
                raise ValueError(ref)
            previous = column
            if not len(cell):
                continue
            kind = cell.get("t", "n")
            if kind == "inlineStr":
                values[column] = _text(cell)
                continue
            (raw,) = cell
            if raw.tag != _V or kind not in ("n", "b"):
                raise ValueError(ref)
            if kind == "b":
                values[column] = {"0": False, "1": True}[raw.text]
                continue
            value = float(raw.text) if any(c in raw.text for c in ".eE") else int(raw.text)
            style = int(cell.get("s", 0))
            if style in book._date_formats:
                value = from_excel(value, book.epoch, timedelta=style in book._timedelta_formats)
            elif int(value) == value:
                value = int(value)
            values[column] = value
        if not any(value != "" for value in values):
            raise ValueError(number)
        data.append(values)
    return data


def filename_counts(ws):
    """Rows of each report. Every cell is read, so a damaged figure is still noticed."""
    rows = sheet_values(ws)
    column = rows[0].index("Filename")
    names = Counter(row[column] for row in rows[1:])
    if not all(isinstance(name, str) and name for name in names):
        raise ValueError("Filename")
    return names
