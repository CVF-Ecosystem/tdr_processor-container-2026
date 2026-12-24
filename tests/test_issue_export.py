from contextlib import closing
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook

from utils import issue_export


def sample(path):
    return {
        "id": "internal-key",
        "filename": path.name,
        "path": str(path),
        "vessel": "TÀU MẪU",
        "voyage": "0023",
        "scope": "Giờ ngưng",
        "reason": "Thiếu giờ kết thúc ngưng.",
        "location": "TDR • D43",
        "hint": "Kiểm tra thời gian ngưng và bổ sung giờ kết thúc.",
        "effect": "Chưa tính năng suất Net.",
    }


def test_operator_can_find_source_and_read_full_warning(tmp_path):
    first = sample(tmp_path / "A" / "Tàu mẫu.xlsx")
    second = sample(tmp_path / "B" / "Tàu mẫu.xlsx")
    second.pop("location")
    second["reason"] = "Cần đối chiếu.\n" * 60
    path = tmp_path / "Kiểm tra.XLSX"
    assert issue_export.write_issues(path, [first, second]) == 2
    with closing(load_workbook(path)) as book:
        assert book.sheetnames == ["Cần kiểm tra"]
        sheet = book.active
        assert sheet.freeze_panes == "B4"
        assert sheet.auto_filter.ref == "A3:I5"
        assert "2 mục" in sheet["A1"].value
        assert "Không nhập lại" in sheet["F2"].value
        assert tuple(c.value for c in sheet[4]) == (
            first["filename"], first["vessel"], "0023", "Giờ ngưng", first["reason"],
            first["location"], first["hint"], first["effect"], first["path"],
        )
        assert sheet["F5"].value is None
        assert sheet["I5"].value == second["path"]
        assert sheet["E5"].value == second["reason"]
        assert sheet["E5"].alignment.wrap_text
        assert 36 < sheet.row_dimensions[5].height <= 409
    assert list(tmp_path.iterdir()) == [path]


def test_untrusted_fields_are_text(tmp_path):
    dest = tmp_path / "list.xlsx"
    issue = sample(tmp_path / "=1+2.xlsx")
    issue.update(vessel="@tag", voyage="#N/A", reason="=1+2", hint="x\x02y", effect="+22")
    issue_export.write_issues(dest, [issue])
    with closing(load_workbook(dest, data_only=False)) as book:
        sheet = book.active
        assert [sheet[key].value for key in ("A4", "B4", "C4", "E4", "G4", "H4")] == [
            "=1+2.xlsx", "@tag", "#N/A", "=1+2", "x�y", "+22",
        ]
        assert all(c.data_type != "f" and not c.hyperlink for c in sheet[4])
    with ZipFile(dest) as archive:
        assert not any("externalLinks" in n or "vbaProject" in n for n in archive.namelist())


def test_empty_list_replaces_previous_issues(tmp_path):
    dest = tmp_path / "list.xlsx"
    issue_export.write_issues(dest, [sample(tmp_path / "a.xlsx")])
    assert issue_export.write_issues(dest, []) == 0
    with closing(load_workbook(dest)) as book:
        assert book.active.max_row == 3
        assert "0 mục" in book.active["A1"].value


def test_invalid_destination_or_excess_text_keeps_old_file(tmp_path):
    source = tmp_path / "input.xlsx"
    dest = tmp_path / "list.xlsx"
    source.write_bytes(b"original")
    dest.write_bytes(b"previous")
    with pytest.raises(ValueError):
        issue_export.write_issues(tmp_path / "bad.xlsm", [])
    with pytest.raises(ValueError):
        issue_export.write_issues(source, [sample(source)])
    with pytest.raises(ValueError, match="32.767"):
        issue_export.write_issues(dest, [dict(sample(source), hint="y" * 32768)])
    assert source.read_bytes() == b"original"
    assert dest.read_bytes() == b"previous"
    assert set(tmp_path.iterdir()) == {dest, source}


@pytest.mark.parametrize("fail_at", ["save", "replace"])
def test_failed_save_does_not_leave_partial_file(tmp_path, monkeypatch, fail_at):
    dest = tmp_path / "list.xlsx"
    dest.write_bytes(b"previous")

    def fail(*args):
        raise PermissionError()

    with monkeypatch.context() as patch:
        if fail_at == "save":
            patch.setattr(issue_export.Workbook, "save", fail)
        else:
            patch.setattr(issue_export.os, "replace", fail)
        with pytest.raises(PermissionError, match="Excel"):
            issue_export.write_issues(dest, [sample(tmp_path / "a.xlsx")])
    assert dest.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [dest]
