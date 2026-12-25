"""Audit and repair a closed copy of a report history."""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import shutil
import sqlite3
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import openpyxl
import pandas as pd

from utils import output_store as store
from utils.source_history import _row, _value
from utils.sqlite_uri import sqlite_uri

ISSUES_TABLE = "_tdr_history_issues"
STATUS_COLUMN = "TDR Status"
TEXT_COLUMNS = {"Filename", "Voyage", "Vessel Name", "QC No.", "Operator", "Port", "Berth"}
READ_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    csv.Error,
    sqlite3.Error,
    BadZipFile,
    ParseError,
    openpyxl.utils.exceptions.InvalidFileException,
)


@dataclass
class Report:
    columns: tuple
    by_name: dict

    @classmethod
    def read(cls, columns, rows):
        columns = tuple(columns)
        if (
            not all(isinstance(c, str) and c for c in columns)
            or len(columns) != len(set(columns))
            or "Filename" not in columns
        ):
            raise ValueError("Invalid report columns")
        position = columns.index("Filename")
        by_name = defaultdict(list)
        for row in rows:
            if len(row) != len(columns):
                raise ValueError("Invalid report row width")
            if not any(v is not None and v != "" for v in row):
                continue
            name = row[position]
            if not isinstance(name, str) or not name:
                raise ValueError("Invalid Filename")
            by_name[name].append(row)
        return cls(columns, dict(by_name))

    def rows(self, name, *, legacy=False, wide=False):
        rows = self.by_name.get(name, ())
        if legacy:
            return Counter(_row(self.columns, row, wide=wide) for row in rows)
        return Counter(
            tuple(
                sorted(
                    (column, value if column in TEXT_COLUMNS and isinstance(value, str) else _value(value))
                    for column, value in zip(self.columns, row)
                    if column != STATUS_COLUMN
                )
            )
            for row in rows
        )


def _excel(path, sheet):
    with closing(openpyxl.load_workbook(path, read_only=True, data_only=True)) as book:
        rows = book[sheet].values
        return Report.read(next(rows, ()), rows)


def _csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, strict=True)
        return Report.read(next(rows, ()), rows)


def _query(conn, table):
    # Callers pass a fixed application table name.
    rows = conn.execute(f'SELECT * FROM "{table}"')  # nosec B608
    return Report.read((item[0] for item in rows.description), rows)


def _load_report(read, errors, label):
    try:
        return read()
    except READ_ERRORS as exc:
        errors[label] = type(exc).__name__
    return None


def _snapshot(root):
    reports = {}
    errors = {}
    hashes = {}
    original_names = {}
    persisted_issues = []
    conn = None
    tables = set()
    try:
        db = root / store.DATABASE
        if db.is_file():
            try:
                conn = sqlite3.connect(sqlite_uri(db, "?mode=ro&immutable=1"), uri=True)
                if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError("Invalid database")
                tables = {
                    item[0] for item in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                if "_tdr_sources" in tables:
                    hashes = dict(conn.execute("SELECT filename, sha256 FROM _tdr_sources"))
                if ISSUES_TABLE in tables:
                    persisted_issues = conn.execute(
                        f"SELECT filename, report, reason FROM {ISSUES_TABLE} ORDER BY 1, 2, 3"  # nosec B608 - constant
                    ).fetchall()
                if "_tdr_versions" in tables:
                    original_names = dict(
                        conn.execute("SELECT alias, source_name FROM _tdr_versions WHERE active = 1")
                    )
            except sqlite3.Error as exc:
                errors["database"] = type(exc).__name__
        for book, sheet, table in store.REPORTS:
            replicas = reports[table] = {}
            xlsx = root / "data_excel" / book
            csv_path = root / "data_csv" / (table + ".csv")
            if xlsx.is_file():
                replicas["excel"] = _load_report(lambda: _excel(xlsx, sheet), errors, f"{table}/excel")
            if table in tables:
                replicas["sqlite"] = _load_report(lambda: _query(conn, table), errors, f"{table}/sqlite")
            if csv_path.is_file():
                replicas["csv"] = _load_report(lambda: _csv(csv_path), errors, f"{table}/csv")
            if table == "delay_details" and "delay_events" in tables:
                replicas["delay_events"] = _load_report(
                    lambda: _query(conn, "delay_events"), errors, f"{table}/delay_events"
                )
    finally:
        if conn is not None:
            conn.close()
    return reports, errors, hashes, original_names, persisted_issues


def _names(*replicas):
    return set().union(*(report.by_name for report in replicas if report is not None))


def _columns(report):
    return set(report.columns) - {STATUS_COLUMN} if report is not None else set()


def _differences(left, right):
    left_columns, right_columns = _columns(left), _columns(right)
    different = []
    for name in sorted(_names(left, right)):
        a = left.rows(name) if left is not None else Counter()
        b = right.rows(name) if right is not None else Counter()
        if a == b:
            continue
        fields = sorted(left_columns ^ right_columns)
        for column in sorted(left_columns & right_columns):

            def values(rows):
                result = Counter()
                for row, count in rows.items():
                    result[dict(row)[column]] += count
                return result

            if values(a) != values(b):
                fields.append(column)
        different.append(
            {
                "filename": name,
                "left_rows": a.total(),
                "right_rows": b.total(),
                "fields": fields or sorted(left_columns & right_columns),
            }
        )
    return {"schema_fields": sorted(left_columns ^ right_columns), "rows": different}


def _sources(source_dir, names, originals):
    if source_dir is None:
        return {}
    directory = Path(source_dir).resolve(strict=True)
    if not directory.is_dir():
        raise NotADirectoryError(directory)
    wanted = {originals.get(name, name).casefold() for name in names}
    found = defaultdict(list)
    for path in sorted(directory.rglob("*")):
        if path.name.casefold() in wanted and path.is_file() and not path.is_symlink():
            found[path.name.casefold()].append(path)
    return {name: found[originals.get(name, name).casefold()] for name in names}


def _audit(root, source_dir):
    store._check_paths(root)
    if store._has_pending(root) or store._sidecars(root):
        return {
            "status": "pending_recovery",
            "reports": {},
            "incomplete": [],
            "blocking": True,
            "errors": {"publication": "Close the app and recover its journal."},
        }, None

    reports, errors, hashes, originals, persisted_issues = snapshot = _snapshot(root)
    names = _names(*(r for replicas in reports.values() for r in replicas.values()))
    sources = _sources(source_dir, names, originals)
    summary_names = _names(*reports["vessel_summary"].values())
    qc_names = _names(*reports["qc_productivity"].values())
    incomplete = [
        {"filename": name, "report": report, "reason": reason} for name, report, reason in persisted_issues
    ]
    confirmed_no_qc = {name for name, _, reason in persisted_issues if reason == "source_has_no_qc"}
    for name in sorted(names):
        if name not in summary_names:
            incomplete.append({"filename": name, "report": "vessel_summary", "reason": "missing_summary"})
        if name not in qc_names and name not in confirmed_no_qc:
            incomplete.append({"filename": name, "report": "qc_productivity", "reason": "missing_qc"})
        if source_dir is not None and not sources[name]:
            incomplete.append({"filename": name, "report": "source", "reason": "missing_source"})

    detail = {}
    blocking = any(not key.endswith("/csv") for key in errors)
    for table, replicas in reports.items():
        comparisons = {}
        sql = replicas.get("sqlite")
        legitimately_empty = (
            table != "vessel_summary" and set(replicas) == {"sqlite"} and sql is not None and not sql.by_name
        )
        for left, right in (
            ("excel", "sqlite"),
            ("sqlite", "csv"),
            ("excel", "csv"),
            ("sqlite", "delay_events"),
        ):
            if legitimately_empty or (right == "delay_events" and right not in replicas):
                continue
            diff = _differences(replicas.get(left), replicas.get(right))
            if diff["rows"] or diff["schema_fields"] or (left in replicas) != (right in replicas):
                comparisons[f"{left}/{right}"] = diff
        if set(comparisons) - {"sqlite/csv", "excel/csv"} or ("csv" in replicas and "sqlite" not in replicas):
            blocking = True
        detail[table] = {
            "rows": {
                kind: sum(len(rows) for rows in report.by_name.values()) if report is not None else None
                for kind, report in replicas.items()
            },
            "differences": comparisons,
        }

    unique = {(item["filename"], item["report"], item["reason"]): item for item in incomplete}
    incomplete = [unique[key] for key in sorted(unique)]
    orphaned = (names | set(hashes)) - summary_names
    if orphaned:
        blocking = True
    if "sqlite" not in reports["vessel_summary"] and any(reports.values()):
        blocking = True
    changed = any(d["differences"] for d in detail.values()) or bool(errors)
    status = (
        "conflicting"
        if blocking
        else "csv_repairable"
        if changed
        else "incomplete"
        if incomplete
        else "consistent"
    )
    if not changed and not blocking:
        try:
            store.check_history(root)
        except READ_ERRORS as exc:
            errors["history"] = type(exc).__name__
            status = "conflicting"
            blocking = True
    return {
        "status": status,
        "reports": detail,
        "incomplete": incomplete,
        "blocking": blocking,
        "errors": errors,
    }, (snapshot, sources)


def audit_history(output_dir, source_dir=None):
    """Inspect a closed copy. All reads, including SQLite, are read-only."""
    root = Path(output_dir).resolve(strict=True)
    result, _ = _audit(root, source_dir)
    return result


def _copy_targets(src, dest):
    for path in sorted(store.TARGETS):
        if (src / path).is_file():
            (dest / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / path, dest / path)


def _write_csv(path, report):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(report.columns)
        writer.writerows(row for rows in report.by_name.values() for row in rows)


def _agreed(replicas, name):
    excel, sql = replicas.get("excel"), replicas.get("sqlite")
    if excel is None and sql is None and "csv" in replicas:
        return False
    if bool(excel) != bool(sql):
        return False
    if excel is not None and _columns(excel) != _columns(sql):
        return False
    primary = sql.rows(name) if sql is not None else Counter()
    alias = replicas.get("delay_events")
    return (
        (excel is None or primary == excel.rows(name))
        and ("delay_events" not in replicas or (alias is not None and primary == alias.rows(name)))
        and not any(report is None for kind, report in replicas.items() if kind != "csv")
    )


def _source_frames(processor, paths, name, expected_hash, reports):
    # A current digest identifies an original even if its old report rows were wrong.
    # Legacy sources need a matching vessel projection from historical evidence.
    sets = defaultdict(list)
    for path in paths:
        try:
            fingerprint = store.digest(path)
        except OSError:
            continue
        sets[fingerprint].append(path)
    if expected_hash:
        paths = sets.get(expected_hash, ())
    elif len(sets) == 1:
        paths = next(iter(sets.values()))
    else:
        return None
    for path in paths:
        worker, parsed, fingerprint = processor._parse_isolated(path)
        if (
            not parsed
            or fingerprint not in sets
            or (expected_hash and fingerprint != expected_hash)
            or store.digest(path) != fingerprint
        ):
            continue
        frames = {}
        projected = worker._report_frames()
        for book, _, table in store.REPORTS:
            frame = projected[book][0].copy()
            if not frame.empty:
                frame["Filename"] = name
                frames[table] = Report.read(frame.columns, frame.itertuples(index=False, name=None))
        vessel = frames.get("vessel_summary")
        if vessel is None:
            continue
        if not expected_hash and not any(
            vessel.rows(name, legacy=True) == old.rows(name, legacy=True)
            for old in reports["vessel_summary"].values()
            if old is not None
        ):
            continue
        # Without a stored digest, overlapping nonempty historical reports must
        # match at least one observed replica before a source can resolve a conflict.
        if not expected_hash and any(
            observed
            and (
                table not in frames
                or not any(
                    frames[table].rows(name, legacy=True, wide=table == "container_details_wide") == row
                    for row in observed
                )
            )
            for table, replicas in reports.items()
            if (
                observed := [
                    report.rows(name, legacy=True, wide=table == "container_details_wide")
                    for report in replicas.values()
                    if report is not None and name in report.by_name
                ]
            )
        ):
            continue
        return frames, fingerprint, path
    return None


def _build_candidate(candidate, backup, processor, snapshot, sources, before):
    from utils.report_versions import backfill, saved_at

    reports, _, hashes, _, _ = snapshot
    names = _names(*(r for replicas in reports.values() for r in replicas.values())) | set(hashes)
    accepted = defaultdict(dict)
    fingerprints = {}
    issues = []
    restored = {}
    for name in sorted(names):
        conflicts = [table for table, replicas in reports.items() if not _agreed(replicas, name)]
        has_qc = name in _names(*reports["qc_productivity"].values())
        source = None
        if conflicts or not has_qc or sources.get(name):
            source = _source_frames(processor, sources.get(name, ()), name, hashes.get(name), reports)
        if source is not None:
            frames, fingerprints[name], path = source
            restored[name] = saved_at(path)
            if store.digest(path) != fingerprints[name]:
                raise OSError("Tệp nguồn thay đổi trong lúc kiểm tra.")
            if "qc_productivity" not in frames:
                issues.append((name, "qc_productivity", "source_has_no_qc"))
            for table, report in frames.items():
                accepted[table][name] = report
            continue
        if name in hashes:
            fingerprints[name] = hashes[name]
        for table, replicas in reports.items():
            report = replicas.get("excel")
            if table in conflicts:
                issues.append((name, table, "unverified_conflict"))
            elif report is not None and name in report.by_name:
                accepted[table][name] = report
        if not has_qc:
            issues.append((name, "qc_productivity", "missing_qc"))
        if (conflicts or not has_qc or name in sources) and not sources.get(name):
            issues.append((name, "source", "missing_source"))
        elif conflicts or not has_qc or (name not in hashes and sources.get(name)):
            issues.append((name, "source", "unverified_source"))

    summary = set(accepted["vessel_summary"])
    for name in sorted(names - summary):
        issues.append((name, "vessel_summary", "missing_verified_summary"))
    for folder in ("data_excel", "data_csv"):
        (candidate / folder).mkdir(parents=True, exist_ok=True)
    if (backup / store.DATABASE).is_file() and "database" not in before["errors"]:
        shutil.copyfile(backup / store.DATABASE, candidate / store.DATABASE)

    final_frames = {}
    for book, sheet, table in store.REPORTS:
        replicas = reports[table]
        selections = [report for name, report in accepted[table].items() if name in summary]
        templates = selections or [report for report in replicas.values() if report is not None]
        if not templates and not replicas and table != "vessel_summary":
            continue
        columns = tuple(dict.fromkeys(c for report in templates for c in report.columns)) or ("Filename",)
        rows = [
            tuple(dict(zip(report.columns, row)).get(column) for column in columns)
            for name, report in accepted[table].items()
            if name in summary
            for row in report.by_name[name]
        ]
        frame = pd.DataFrame(rows, columns=columns, dtype=object)
        if table == "vessel_summary":
            from utils.report_versions import issue_note, statuses

            notes = statuses(frame.to_dict("records"), set(accepted["qc_productivity"]))
            for alias, _, reason in issues:
                message = issue_note(reason)
                if alias in notes:
                    if reason == "source_has_no_qc":
                        from utils.report_versions import NO_QC

                        notes[alias] = notes[alias].replace(NO_QC, "").strip()
                    if message not in notes[alias]:
                        notes[alias] = (notes[alias] + " " + message).strip()
                else:
                    for key in notes:
                        notes[key] += f" {alias}: {message}"
            frame[STATUS_COLUMN] = frame["Filename"].map(notes)
        final_frames[book] = frame
        path = candidate / "data_excel" / book
        # Use the existing Excel export format with a header, even for an empty
        # repaired report. No historical target needs to be deleted for publishing.
        frame.to_excel(path, sheet_name=sheet, index=False, engine="openpyxl")
    processor.source_hashes = {name: fingerprints[name] for name in summary if name in fingerprints}
    processor._save_csv_files(final_frames)
    with closing(sqlite3.connect(candidate / store.DATABASE)) as conn, conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        for book, _, table in store.REPORTS:
            if book in final_frames:
                frame = processor._prepare_df_for_sqlite(final_frames[book])
                frame.to_sql(table, conn, if_exists="replace", index=False)
                if table == "delay_details":
                    frame.to_sql("delay_events", conn, if_exists="replace", index=False)
        conn.execute("DROP TABLE IF EXISTS _tdr_sources")
        conn.execute("CREATE TABLE _tdr_sources (filename TEXT PRIMARY KEY, sha256 TEXT NOT NULL)")
        conn.executemany("INSERT INTO _tdr_sources VALUES (?, ?)", processor.source_hashes.items())
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "_tdr_versions" in tables:
            conn.executemany(
                "DELETE FROM _tdr_versions WHERE alias = ? AND active=1",
                [(name,) for name in names - summary],
            )
        for name, modified in restored.items():
            backfill(conn, name, fingerprints[name], modified)
        conn.execute(f"""CREATE TABLE IF NOT EXISTS {ISSUES_TABLE} (
            filename TEXT NOT NULL, report TEXT NOT NULL, reason TEXT NOT NULL,
            PRIMARY KEY (filename, report, reason))""")
        conn.executemany(f"DELETE FROM {ISSUES_TABLE} WHERE filename = ?",  # nosec B608 - constant
                         [(name,) for name in restored])
        conn.executemany(f"INSERT OR IGNORE INTO {ISSUES_TABLE} VALUES (?, ?, ?)", issues)
    return sorted(set(issues)), restored


def _report_digest(root):
    store._check_paths(root)
    entries = [(p.as_posix(), store.digest(root / p)) for p in sorted(store.TARGETS) if (root / p).is_file()]
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()


def _source_digest(sources):
    # Count distinct copies and notice edits even if a file keeps its name and mtime.
    def fingerprint(path):
        try:
            return store.digest(path)
        except OSError:
            # Match _source_frames: a locked workbook is unverified, retry when readable.
            return "unreadable"

    entries = [(name, sorted(fingerprint(p) for p in paths)) for name, paths in sorted(sources.items())]
    return hashlib.sha256(json.dumps(entries).encode()).hexdigest()


def _previous_repair(root, reports, inputs):
    """Only reuse a finished inspection of the same reports and source bytes."""
    for evidence in root.glob(".tdr-history-*"):
        receipt = evidence / "repair.json"
        try:
            if receipt.resolve() != receipt.absolute() or not receipt.is_file():
                continue
            record = json.loads(receipt.read_text(encoding="utf8"))
            if not isinstance(record, dict) or record.get("format") != 1:
                continue
            if record.get("reports") != reports or record.get("inputs") != inputs:
                continue
            original = evidence / "original"
            if not original.is_dir() or record.get("backup") != _report_digest(original):
                continue
            if record.get("action") == "history_restored":
                return {"backup": str(original)}
            candidate = evidence / "candidate"
            if record.get("action") == "candidate_ready" and (candidate / store.DATABASE).is_file():
                # The candidate may already have received later imports. Never overwrite it.
                store._check_paths(candidate)
                return {"backup": str(original), "candidate": str(candidate)}
        except (OSError, ValueError, RuntimeError):
            # An invalid receipt or redirected backup cannot prove a completed repair.
            continue
    return None


def repair_history(output_dir, source_dir=None):
    """Restore CSV or build an isolated candidate and retain a recovery copy.

    Publish a fully verified candidate. A partial candidate can receive new
    imports independently while the operator retains the old evidence.
    """
    root = Path(output_dir).resolve(strict=True)
    before = audit_history(root, source_dir)
    result = {"action": "unchanged", "before": before, "after": before, "backup": None, "candidate": None}
    if before["status"] == "pending_recovery":
        return result

    with store.output_lock(root):
        before, data = _audit(root, source_dir)
        result.update(before=before, after=before)
        if data is None:
            return result
        snapshot, sources = data
        reports, _, hashes, _, prior_issues = snapshot
        missing = {item["filename"] for item in before["incomplete"] if item["reason"] == "missing_source"}
        recorded = {name for name, _, reason in prior_issues if reason == "missing_source"}
        verify_sources = source_dir is not None and (
            missing != recorded or any(paths and name not in hashes for name, paths in sources.items())
        )
        try_sources = any(
            sources.get(item["filename"]) for item in before["incomplete"] if item["reason"] == "missing_qc"
        )
        if not before["blocking"] and not try_sources and not verify_sources:
            if before["status"] == "csv_repairable":
                with store.stage_outputs(root) as work:
                    for _, _, table in store.REPORTS:
                        report = reports[table].get("sqlite")
                        if report is not None and (
                            f"{table}/csv" in before["errors"]
                            or "sqlite/csv" in before["reports"][table]["differences"]
                        ):
                            _write_csv(work / "data_csv" / (table + ".csv"), report)
                    after, _ = _audit(work, source_dir)
                    if after["status"] not in {"consistent", "incomplete"}:
                        raise OSError(store.INCOMPLETE)
                result.update(action="csv_restored", after=after)
            return result

        from report_processor import ReportProcessor

        reports_digest = _report_digest(root)
        inputs_digest = _source_digest(sources)
        previous = _previous_repair(root, reports_digest, inputs_digest)
        if previous:
            result.update(previous)
            return result

        evidence = Path(tempfile.mkdtemp(prefix=".tdr-history-", dir=root))
        backup, candidate = evidence / "original", evidence / "candidate"
        backup.mkdir()
        _copy_targets(root, backup)
        backup_digest = _report_digest(backup)
        if backup_digest != reports_digest:
            raise OSError("Bộ báo cáo đã thay đổi trong lúc sao lưu.")
        result["backup"] = str(backup)
        # Build under the same report root so normal processing can open it directly.
        processor = ReportProcessor(output_dir=candidate)
        issues, restored = _build_candidate(candidate, backup, processor, snapshot, sources, before)
        after, _ = _audit(candidate, source_dir)
        if after["status"] not in {"consistent", "incomplete"}:
            raise OSError(store.INCOMPLETE)
        result.update(
            action="candidate_ready", candidate=str(candidate), after=after, restored=sorted(restored)
        )
        unresolved = any(
            reason in {"unverified_conflict", "missing_verified_summary"} for _, _, reason in issues
        )
        unreadable_history = any(not name.endswith("/csv") for name in before["errors"])
        if _report_digest(root) != reports_digest or _source_digest(sources) != inputs_digest:
            raise OSError("Bộ báo cáo hoặc tệp nguồn đã thay đổi trong lúc đối chiếu.")
        if not unresolved and not unreadable_history:
            reports_digest = _report_digest(candidate)
            with store.stage_outputs(root) as work:
                _copy_targets(candidate, work)
                check, _ = _audit(work, source_dir)
                if check["status"] not in {"consistent", "incomplete"}:
                    raise OSError(store.INCOMPLETE)
            result.update(action="history_restored", candidate=None)
            # Only the new working copy is disposable. Never prune original or
            # an unresolved candidate that may be in use by the operator.
            if candidate.resolve() == candidate.absolute() and candidate.parent == evidence:
                store._cleanup(candidate)
        receipt = {
            "format": 1,
            "reports": reports_digest,
            "backup": backup_digest,
            "inputs": inputs_digest,
            "action": result["action"],
        }
        try:
            (evidence / "repair.json").write_text(json.dumps(receipt), encoding="utf8")
        except OSError:
            # Publication has already succeeded. Do not signal a failed import.
            logging.warning("Không lưu được dấu đối chiếu. Lần sau có thể phải kiểm lại.")
            result["receipt_failed"] = True
        return result
