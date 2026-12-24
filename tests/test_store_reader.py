"""The short Excel count must agree with the full reader and leave every doubtful file to it."""
from contextlib import closing
from zipfile import ZIP_DEFLATED, ZipFile

import openpyxl
import pandas as pd
import pytest

from utils import output_store
from utils.excel_handler import read_table
from utils.output_store import _excel_rows
from utils.own_excel import filename_counts, sheet_values

NAMES = ["a & b <1>.xlsx", "Tàu  hai  .xlsx", "a & b <1>.xlsx", "_x000D_.xlsx"]
SHEET = "xl/worksheets/sheet1.xml"


@pytest.fixture
def book(tmp_path):
    path = tmp_path / "store.xlsx"
    pd.DataFrame({"Voyage": ["01S", "02S", "03S", "04S"], "Filename": NAMES, "Moves": [1, 2.5, None, 4]}).to_excel(
        path, sheet_name="Data", index=False, engine="openpyxl")
    return path


def short(path):
    with closing(openpyxl.load_workbook(path, read_only=True)) as wb:
        return filename_counts(wb["Data"])


def full(path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(output_store, "filename_counts", lambda ws: 1 / 0)
        return _excel_rows(path, "Data")


def rewrite(path, old, new):
    with ZipFile(path) as source:
        parts = {name: source.read(name) for name in source.namelist()}
    parts[SHEET] = parts[SHEET].replace(b'" />', b'"/>')  # Written without lxml.
    assert parts[SHEET].count(old) == 1
    parts[SHEET] = parts[SHEET].replace(old, new)
    with ZipFile(path, "w", ZIP_DEFLATED) as dest:
        for name, content in parts.items():
            dest.writestr(name, content)


def test_short_count_equals_full_reader(book, monkeypatch):
    assert short(book) == full(book, monkeypatch) == _excel_rows(book, "Data")
    assert sum(short(book).values()) == 4 and short(book)[NAMES[0]] == 2


def test_file_saved_by_a_spreadsheet_program_uses_the_full_reader(book, monkeypatch):
    # Excel and XlsxWriter keep text in a shared table, not in the cells.
    pd.read_excel(book).to_excel(book, sheet_name="Data", index=False, engine="xlsxwriter")
    with pytest.raises(Exception):
        short(book)
    assert sum(_excel_rows(book, "Data").values()) == 4
    assert _excel_rows(book, "Data") == full(book, monkeypatch)


@pytest.mark.parametrize("old,new", [
    (b'<c r="B3" t="inlineStr">', b'<c r="D3" t="inlineStr">'),  # Name moved to another column.
    (b'<dimension ref="A1:C5"/>', b'<dimension ref="A1:C4"/>'),  # Fewer rows declared than stored.
    (b"<t>_x000D_.xlsx</t>", b"<r><t>two</t></r><r><t>.xlsx</t></r>"),  # Partly bold.
    (b"<is><t>_x000D_.xlsx</t></is>", b""),
])
def test_unusual_sheet_is_left_to_the_full_reader(book, monkeypatch, old, new):
    rewrite(book, old, new)
    with pytest.raises(Exception):
        short(book)
    assert _excel_rows(book, "Data") == full(book, monkeypatch)


def test_cell_left_out_is_blank_in_both_readers(book, monkeypatch):
    rewrite(book, b'<c r="A4" t="inlineStr"><is><t>03S</t></is></c>', b"")
    assert short(book) == full(book, monkeypatch)
    pd.testing.assert_frame_equal(read_table(book, "Data"), pd.read_excel(book, sheet_name="Data", engine="openpyxl"))


def test_changed_or_damaged_sheet_is_not_accepted(book):
    good = _excel_rows(book, "Data")
    rewrite(book, b"<t>_x000D_.xlsx</t>", b"<t>other.xlsx</t>")
    assert _excel_rows(book, "Data") != good
    rewrite(book, b"</sheetData>", b"")
    with pytest.raises(Exception):
        _excel_rows(book, "Data")


def own(path):
    with closing(openpyxl.load_workbook(path, read_only=True)) as wb:
        return sheet_values(wb["Data"])


def test_whole_table_equals_pandas_for_every_kind_of_value(tmp_path):
    path = tmp_path / "store.xlsx"
    frame = pd.DataFrame({
        "Filename": NAMES,
        "ATB": pd.to_datetime(["2026-01-01 08:00", None, "2026-12-23 15:30:59", "1900-01-01"], format="ISO8601"),
        "Moves": [1, 2.5, None, -4e-7],
        "Whole": [7.0, 0.0, 1e15, None],
        "Mixed": ["001", 1, True, pd.Timestamp("2026-01-01")],
        "Stop": pd.to_timedelta(["1h", "30h", None, "15min"]),
        "Note": ["NA", "", " cách ", None],
        "Empty": [None] * 4,
    })
    frame.to_excel(path, sheet_name="Data", index=False, engine="openpyxl")
    assert len(own(path)) == 5  # Read without falling back.
    for options in ({}, dict(dtype={"Filename": str, "Mixed": str}, keep_default_na=False, na_values=[""])):
        pd.testing.assert_frame_equal(
            read_table(path, "Data", **options), pd.read_excel(path, sheet_name="Data", engine="openpyxl", **options))


@pytest.mark.parametrize("old,new", [
    (b'<c r="C3" t="n"><v>2.5</v></c>', b'<c r="C3" t="str"><f>1+1</f><v>2</v></c>'),  # A formula typed by hand.
    (b'<c r="C3" t="n"><v>2.5</v></c>', b'<c r="C3" t="e"><v>#DIV/0!</v></c>'),
    (b'<c r="C3" t="n"><v>2.5</v></c>', b'<c r="E3" t="n"><v>2.5</v></c>'),
    (b'<row r="4">', b'<row r="7">'),
])
def test_table_with_unknown_cells_uses_pandas(book, old, new):
    rewrite(book, old, new)
    with pytest.raises(Exception):
        own(book)
    pd.testing.assert_frame_equal(read_table(book, "Data"), pd.read_excel(book, sheet_name="Data", engine="openpyxl"))


def test_damaged_figure_is_refused_before_anything_is_saved(tmp_path, monkeypatch):
    """The Filename column is intact here, so only a full look at the row notices it."""
    from report_processor import ReportProcessor
    from tests.test_source_history import crane_report
    from utils.output_store import REPORTS

    monkeypatch.chdir(tmp_path)
    source, root = tmp_path / "crane.xlsx", tmp_path / "out"
    crane_report(source)
    assert ReportProcessor(output_dir=root).process_tdr_files(
        [source], confirm_review=lambda *_: True)["processed_count"] == 1
    store = root / "data_excel" / REPORTS[1][0]
    rewrite(store, b"<v>150</v>", b"<v>15x</v>")
    with pytest.raises(ValueError):
        output_store.check_history(root)
    before = output_store.digest(root / output_store.DATABASE)
    again = ReportProcessor(output_dir=root).process_tdr_files([source])
    assert again.get("export_failed") or again.get("fatal")
    assert output_store.digest(root / output_store.DATABASE) == before


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-16-le"])
def test_document_type_is_refused_in_any_encoding(tmp_path, encoding):
    from utils import plain_xml
    from utils.report_versions import saved_at

    core = ('<cp:p xmlns:cp="c" xmlns:dcterms="http://purl.org/dc/terms/">'
            '<dcterms:modified>2026-01-01T00:00:00Z</dcterms:modified></cp:p>')
    path = tmp_path / "report.xlsx"

    def stamp(text):
        with ZipFile(path, "w") as book:
            book.writestr("docProps/core.xml", text.encode(encoding))
        return saved_at(path)

    assert bool(stamp(core)) == (encoding == "utf-8")
    grown = '<!DOCTYPE p [<!ENTITY a "x"><!ENTITY b "&a;&a;&a;">]>' + core
    assert stamp(grown) is None
    with pytest.raises(ValueError):
        plain_xml.parse(grown.encode(encoding))
