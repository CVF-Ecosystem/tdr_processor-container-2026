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


def test_repeated_unverified_legacy_repair_is_a_noop_until_input_changes(history):
    root, originals = history
    original = originals / "known.xlsx"
    first = original.read_bytes()
    with closing(sqlite3.connect(root / store.DATABASE)) as conn, conn:
        conn.execute("DROP TABLE _tdr_versions")
        conn.execute("DROP TABLE _tdr_sources")
    workbook(original, voyage="other")
    first_result = repair.repair_history(root, originals)
    assert first_result["action"] == "history_restored"
    assert first_result["candidate"] is None
    assert Path(first_result["backup"]).is_dir()
    assert not store.check_history(root)[1]
    before = {p: store.digest(p) for p in root.rglob("*") if p.is_file()}
    for _ in range(3):
        result = repair.repair_history(root, originals)
        assert result["action"] == "unchanged"
        assert any(row["reason"] == "unverified_source" for row in result["after"]["incomplete"])
    assert {p: store.digest(p) for p in root.rglob("*") if p.is_file()} == before
    assert len(list(root.glob(".tdr-history-*"))) == 1

    original.write_bytes(first)
    assert repair.repair_history(root, originals)["action"] == "history_restored"
    assert store.check_history(root)[1] == {original.name: store.digest(original)}
    assert repair.repair_history(root, originals)["action"] == "unchanged"


def test_same_conflict_reuses_verified_candidate_and_preserves_backup(history):
    root, _ = history
    with closing(sqlite3.connect(root / store.DATABASE)) as conn, conn:
        conn.execute("UPDATE vessel_summary SET Voyage='changed'")
    before = _snapshot(root)
    pending = repair.repair_history(root)
    assert pending["action"] == "candidate_ready"
    again = repair.repair_history(root)
    assert again["action"] == "unchanged"
    assert again["candidate"] == pending["candidate"]
    assert Path(again["candidate"]).is_dir()
    assert len(list(root.glob(".tdr-history-*"))) == 1
    assert _snapshot(root) == _snapshot(Path(pending["backup"])) == before
    with closing(sqlite3.connect(root / store.DATABASE)) as conn, conn:
        conn.execute("UPDATE vessel_summary SET Voyage='different'")
    assert repair.repair_history(root)["action"] == "candidate_ready"
    assert _snapshot(Path(pending["backup"])) == before


def test_repair_does_not_reuse_a_damaged_backup(history):
    root, _ = history
    with closing(sqlite3.connect(root / store.DATABASE)) as conn, conn:
        conn.execute("UPDATE vessel_summary SET Voyage='changed'")
    first = repair.repair_history(root)
    backup = Path(first["backup"])
    (backup / store.DATABASE).unlink()
    second = repair.repair_history(root)
    assert second["action"] == "candidate_ready"
    assert second["backup"] != first["backup"]
    assert _snapshot(Path(second["backup"])) == _snapshot(root)
    assert Path(first["candidate"]).is_dir()


def test_repair_receipt_expires_when_locked_source_becomes_readable(history, monkeypatch):
    root, originals = history
    source = originals / "known.xlsx"
    digest = store.digest

    def locked(path):
        if path == source:
            raise PermissionError(path)
        return digest(path)

    with monkeypatch.context() as lock:
        lock.setattr(store, "digest", locked)
        first = repair.repair_history(root, originals)
        assert any(i["reason"] == "unverified_source" for i in first["after"]["incomplete"])
        assert repair.repair_history(root, originals)["action"] == "unchanged"
    retry = repair.repair_history(root, originals)
    assert retry["action"] == "history_restored"
    assert retry["restored"] == [source.name]
    assert not any(i["reason"] == "unverified_source" for i in retry["after"]["incomplete"])
