"""History repair exercises the reports used by normal imports."""

import csv
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from report_processor import ReportProcessor
from tests.test_batch_accounting import workbook
from utils import history_repair as repair
from utils import output_store as store


@pytest.fixture
def history(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    originals = tmp_path / "originals"
    originals.mkdir()
    source = originals / "known.xlsx"
    workbook(source, voyage="001")
    outputs = tmp_path / "outputs"
    assert ReportProcessor(output_dir=outputs).process_tdr_files([source])["processed_count"] == 1
    return outputs, originals


def _snapshot(root):
    return {path: store.digest(root / path) for path in store.TARGETS if (root / path).is_file()}


def test_audit_and_csv_repair_preserve_codes_and_name_incomplete(history):
    root, originals = history
    text = root / "data_csv" / "vessel_summary.csv"
    with text.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    rows[0]["Voyage"] = "1"
    with text.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    before = _snapshot(root)
    audit = repair.audit_history(root, originals)
    assert audit["status"] == "csv_repairable"
    mismatch = audit["reports"]["vessel_summary"]["differences"]["sqlite/csv"]["rows"][0]
    assert mismatch == {"filename": "known.xlsx", "left_rows": 1, "right_rows": 1, "fields": ["Voyage"]}
    assert {"filename": "known.xlsx", "report": "qc_productivity", "reason": "missing_qc"} in audit[
        "incomplete"
    ]
    assert _snapshot(root) == before
    assert repair.repair_history(root)["action"] == "csv_restored"
    assert _snapshot(root)[store.DATABASE] == before[store.DATABASE]
    with text.open(encoding="utf-8-sig", newline="") as stream:
        assert next(csv.DictReader(stream))["Voyage"] == "001"
    text.unlink()
    assert repair.repair_history(root)["action"] == "csv_restored"


def test_original_resolves_conflict_and_preserves_old_bytes(history):
    root, originals = history
    with closing(sqlite3.connect(root / store.DATABASE)) as conn, conn:
        conn.execute('UPDATE vessel_summary SET "Voyage" = ?', ("corrupt",))
    before = _snapshot(root)
    result = repair.repair_history(root, originals)
    assert result["action"] == "history_restored"
    assert result["restored"] == ["known.xlsx"]
    assert _snapshot(Path(result["backup"])) == before
    assert store.check_history(root)[0] == {"known.xlsx"}
    with closing(sqlite3.connect(root / store.DATABASE)) as conn:
        assert conn.execute('SELECT "Voyage" FROM vessel_summary').fetchone() == ("001",)


def test_unresolved_conflict_preserves_evidence_and_continues_on_candidate(history, tmp_path):
    root, _ = history
    extra = tmp_path / "second.xlsx"
    workbook(extra, voyage="02")
    processor = ReportProcessor(output_dir=root)
    assert processor.process_tdr_files([extra])["processed_count"] == 1
    with closing(sqlite3.connect(root / store.DATABASE)) as conn, conn:
        conn.execute('UPDATE vessel_summary SET "Voyage" = ? WHERE Filename = ?', ("bad", "known.xlsx"))
    before = _snapshot(root)
    result = repair.repair_history(root)
    assert result["action"] == "candidate_ready"
    assert _snapshot(root) == before == _snapshot(Path(result["backup"]))
    candidate = Path(result["candidate"])
    assert store.check_history(candidate)[0] == {"second.xlsx"}
    assert {"filename": "known.xlsx", "report": "source", "reason": "missing_source"} in result["after"][
        "incomplete"
    ]
    new = tmp_path / "new.xlsx"
    workbook(new, voyage="03")
    imported = ReportProcessor(output_dir=candidate).process_tdr_files([new])
    assert imported["processed_count"] == 1
    assert store.check_history(candidate)[0] == {"second.xlsx", "new.xlsx"}
    assert {"filename": "known.xlsx", "report": "vessel_summary", "reason": "unverified_conflict"} in (
        repair.audit_history(candidate)["incomplete"]
    )


def test_audit_counts_duplicates_and_stops_on_pending_recovery(history):
    root, _ = history
    with closing(sqlite3.connect(root / store.DATABASE)) as conn, conn:
        conn.execute("INSERT INTO vessel_summary SELECT * FROM vessel_summary")
    audit = repair.audit_history(root)
    diff = audit["reports"]["vessel_summary"]["differences"]["excel/sqlite"]["rows"]
    assert [(item["left_rows"], item["right_rows"]) for item in diff] == [(1, 2)]
    journal = root / store.SQLITE_SIDECARS[-1]
    journal.write_bytes(b"synthetic journal")
    assert repair.audit_history(root)["status"] == "pending_recovery"
    assert repair.repair_history(root)["action"] == "unchanged"
    assert journal.read_bytes() == b"synthetic journal"


def test_unreadable_history_cannot_replace_the_original(history):
    root, _ = history
    (root / store.DATABASE).write_bytes(b"not a database")
    (root / store.SUMMARY).write_bytes(b"not a workbook")
    (root / "data_csv" / "vessel_summary.csv").write_bytes(b"not a report")
    before = _snapshot(root)
    result = repair.repair_history(root)
    assert result["action"] == "candidate_ready"
    assert _snapshot(root) == before == _snapshot(Path(result["backup"]))
    assert store.check_history(Path(result["candidate"]))[0] == set()


def test_missing_source_is_named_and_new_imports_continue(history, tmp_path):
    from utils.report_versions import history_warnings

    root, originals = history
    (originals / "known.xlsx").unlink()
    result = repair.repair_history(root, originals)
    assert result["action"] == "history_restored"
    assert any("Thiếu tệp nguồn" in item["reason"] for item in history_warnings(root))
    extra = tmp_path / "more.xlsx"
    workbook(extra, voyage="002")
    assert ReportProcessor(output_dir=root).process_tdr_files([extra])["processed_count"] == 1
    assert len(store.check_history(root)[0]) == 2
    with closing(sqlite3.connect(root / store.DATABASE)) as conn:
        assert (
            "Thiếu tệp nguồn"
            in conn.execute(
                'SELECT "TDR Status" FROM vessel_summary WHERE Filename=?', ("known.xlsx",)
            ).fetchone()[0]
        )
