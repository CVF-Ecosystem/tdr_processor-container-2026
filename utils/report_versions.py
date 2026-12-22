"""Report revision identities, active export aliases and reversible snapshots."""

from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
import csv
import hashlib
import json
from pathlib import Path
import sqlite3
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

import pandas as pd

import config
from utils.output_store import DATABASE, REPORTS, digest

STATUS = "TDR Status"
NO_QC = "Chưa đủ chi tiết QC. Tổng tạm tính."
REVIEW = "Cần đối chiếu các bản cùng tàu và chuyến. Tổng tạm tính."


def saved_at(path):
    """Never accept a synthesized openpyxl default or filesystem copy time."""
    try:
        with ZipFile(path) as archive:
            member = "docProps/core.xml"
            if archive.namelist().count(member) != 1 or archive.getinfo(member).file_size > 262144:
                return None
            raw = archive.read(member)
        if b"<!DOCTYPE" in raw.upper():
            return None
        nodes = ElementTree.fromstring(raw).findall("{http://purl.org/dc/terms/}modified")
        if len(nodes) != 1:
            return None
        value = datetime.fromisoformat((nodes[0].text or "").strip().replace("Z", "+00:00"))
        if value.tzinfo is None:
            return None
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (BadZipFile, ValueError, ElementTree.ParseError, OSError, OverflowError, RuntimeError):
        return None


def _text(value):
    return "" if pd.isna(value) else " ".join(str(value).split()).casefold()


def voyage(row):
    vessel = _text(row.get("Vessel Name"))
    number = _text(row.get("Voyage"))
    try:
        stamp = pd.Timestamp(row.get("ATB"))
        atb = "" if pd.isna(stamp) else stamp.isoformat(timespec="seconds")
    except (TypeError, ValueError):
        atb = ""
    return vessel, number, atb


def _tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _rows(conn, table):
    return [dict(row) for row in conn.execute(f'SELECT * FROM "{table}"')]


def _connect(root):
    conn = sqlite3.connect((Path(root) / DATABASE).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def history_warnings(root):
    """Return named coverage gaps, including on installations predating the index."""
    if not (Path(root) / DATABASE).is_file():
        summary = Path(root) / "data_csv" / "vessel_summary.csv"
        if not summary.is_file():
            return []
        with summary.open(encoding="utf-8-sig", newline="") as stream:
            return [
                dict(
                    filename=row["Filename"],
                    report_id=row["Filename"],
                    reason="Thiếu kho SQLite. Tổng tạm tính từ CSV.",
                )
                for row in csv.DictReader(stream)
            ]
    with closing(_connect(root)) as conn:
        tables = _tables(conn)
        issues = []
        if "_tdr_history_issues" in tables:
            issues.extend(
                dict(filename=r[0], reason=issue_note(r[1]), report_id=r[0])
                for r in conn.execute("SELECT DISTINCT filename,reason FROM _tdr_history_issues")
            )
        if "vessel_summary" not in tables:
            return issues
        vessels = _rows(conn, "vessel_summary")
        ids = {}
        if "_tdr_versions" in tables:
            ids = dict(conn.execute("SELECT alias, report_id FROM _tdr_versions WHERE active=1"))
        qc = (
            {r[0] for r in conn.execute("SELECT DISTINCT Filename FROM qc_productivity")}
            if "qc_productivity" in tables
            else set()
        )
        for name, reason in statuses(vessels, qc).items():
            if reason and not any(i["filename"] == name and i["reason"] == reason for i in issues):
                issues.append(dict(filename=name, reason=reason, report_id=ids.get(name, name)))
        grouped = {}
        for item in issues:
            name = item["filename"]
            item["report_id"] = ids.get(name, name)
            if name not in grouped:
                grouped[name] = item
            elif item["reason"] != NO_QC or "QC" not in grouped[name]["reason"]:
                grouped[name]["reason"] += " " + item["reason"]
        return list(grouped.values())


def issue_note(reason):
    return {
        "missing_qc": NO_QC,
        "source_has_no_qc": "Tệp nguồn không có dòng QC. Tổng tạm tính.",
        "missing_source": "Thiếu tệp nguồn. Tổng tạm tính.",
        "unverified_source": "Chưa xác minh tệp nguồn. Tổng tạm tính.",
        "missing_verified_summary": "Chưa có dòng tàu xác minh được. Tổng tạm tính.",
        "unverified_conflict": "Số liệu cũ chưa khớp. Tổng tạm tính.",
    }.get(reason, "Chưa đủ chi tiết. Tổng tạm tính.")


def statuses(rows, qc):
    counts = defaultdict(int)
    for row in rows:
        counts[voyage(row)[:2]] += 1
    result = {}
    for row in rows:
        name = row.get("Filename")
        if not name:
            continue
        pair = voyage(row)[:2]
        notes = []
        if name not in qc:
            notes.append(NO_QC)
        if all(pair) and counts[pair] > 1:
            notes.append(REVIEW)
        result[name] = " ".join(notes)
    return result


def _schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS _tdr_versions(
        alias TEXT NOT NULL, report_id TEXT PRIMARY KEY, source_name TEXT NOT NULL,
        sha256 TEXT, modified TEXT, active INTEGER NOT NULL, payload TEXT)""")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS _tdr_live ON _tdr_versions(alias) WHERE active=1")


def backfill(conn, alias, fingerprint, modified):
    _schema(conn)
    current = conn.execute("SELECT sha256 FROM _tdr_versions WHERE active=1 AND alias=?", (alias,)).fetchone()
    if current:
        if current[0] and current[0] != fingerprint:
            raise ValueError("Mã nguồn khác bản đang dùng. Cần đối chiếu.")
        conn.execute(
            "UPDATE _tdr_versions SET sha256=?,modified=COALESCE(modified,?) WHERE active=1 AND alias=?",
            (fingerprint, modified, alias),
        )
    else:
        conn.execute(
            "INSERT INTO _tdr_versions VALUES (?,?,?,?,?,1,NULL)",
            (alias, uuid4().hex, alias, fingerprint, modified),
        )


@dataclass
class Version:
    alias: str
    report_id: str
    source_name: str
    sha256: str | None
    modified: str | None
    trip: tuple
    payload: str | None = None

    def save(self, conn, active):
        conn.execute(
            """INSERT INTO _tdr_versions VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(report_id) DO UPDATE SET active=excluded.active, payload=excluded.payload,
            modified=excluded.modified, sha256=excluded.sha256, alias=excluded.alias""",
            (
                self.alias,
                self.report_id,
                self.source_name,
                self.sha256,
                self.modified,
                int(active),
                None if active else self.payload,
            ),
        )


def encode(frames):
    return json.dumps(
        {
            book: json.loads(df.to_json(orient="split", date_format="iso", double_precision=15))
            for book, df in frames.items()
            if not df.empty
        },
        ensure_ascii=False,
    )


def _restore_temporal(value):
    """Reverse the ISO date, datetime and clock strings stored in SQLite."""
    if not isinstance(value, str) or not value:
        return value
    try:
        if len(value) == 10 and value[4] == "-":
            return date.fromisoformat(value)
        if len(value) >= 5 and value[2] == ":":
            parsed = time.fromisoformat(value)
        elif len(value) >= 16 and value[10] in (" ", "T"):
            parsed = datetime.fromisoformat(value)
        else:
            return value
        return parsed if parsed.tzinfo is None else value
    except ValueError:
        return value


def decode(version):
    # Convert only schema-defined fields. Identifiers and notes stay literal.
    temporal = {
        config.VESSEL_MASTER_FILE: config.VESSEL_DATETIME_COLS_FORMAT,
        config.QC_MASTER_FILE: ["ATB", "ATD", *config.QC_TIME_COLS_FORMAT],
        config.QC_OPERATOR_MASTER_FILE: ["ATB", "ATD", *config.QC_TIME_COLS_FORMAT],
        config.DELAY_MASTER_FILE: config.DELAY_DATETIME_COLS_FORMAT,
    }
    frames = {}
    for book, data in json.loads(version.payload).items():
        df = pd.DataFrame(data["data"], columns=data["columns"])
        if set(df["Filename"]) != {version.alias}:
            raise ValueError("Bản lưu không khớp báo cáo.")
        for column in temporal.get(book, ()):
            if column in df:
                df[column] = df[column].map(_restore_temporal)
        frames[book] = df
    return frames


class Versions:
    def __init__(self, root, hashes):
        self.live = {}
        self.retired = {}
        self.added = {}
        self.removed = {}
        self.archive = []
        self.messages = []
        self.issues = []
        self.root = root
        if not (root / DATABASE).exists():
            return
        with closing(_connect(root)) as conn:
            tables = _tables(conn)
            if "_tdr_history_issues" in tables:
                self.issues = list(conn.execute("SELECT DISTINCT filename,reason FROM _tdr_history_issues"))
            records = {}
            if "_tdr_versions" in tables:
                for row in conn.execute(
                    "SELECT alias,report_id,source_name,sha256,modified,active FROM _tdr_versions"
                ):
                    item = dict(row)
                    active = item.pop("active")
                    ver = Version(**item, trip=())
                    if active:
                        records[ver.alias] = ver
                    else:
                        self.retired[ver.report_id] = ver
            for row in _rows(conn, "vessel_summary"):
                alias = row["Filename"]
                ver = records.get(alias) or Version(alias, uuid4().hex, alias, hashes.get(alias), None, ())
                ver.trip = voyage(row)
                if alias in self.live:
                    raise ValueError("Nhiều báo cáo dùng chung mã. Cần đối chiếu lịch sử.")
                self.live[alias] = ver

    def new(self, name, fingerprint, modified, trip, old=None):
        uid = uuid4().hex
        used = {a.casefold() for a in self.live if old is None or a != old.alias}
        used.update(a.casefold() for a in self.added)
        used.update(a.casefold() for a, reason in self.issues if reason == "missing_verified_summary")
        alias = name if name.casefold() not in used else f"{Path(name).stem} [{uid[:12]}]{Path(name).suffix}"
        return Version(alias, uid, name, fingerprint, modified, trip)

    def replace(self, old, new):
        if old:
            self.removed[old.alias] = old
            self.messages.append(
                f"Đã thay {old.alias} ({old.report_id[:8]}) bằng {new.alias} ({new.report_id[:8]})."
            )
        self.added[new.alias] = new

    def snapshot(self, conn):
        """Run before rewriting any table in the staged database."""
        _schema(conn)
        tables = _tables(conn)
        for name, old in self.removed.items():
            frames = {}
            for book, _, table in REPORTS:
                if table in tables:
                    frames[book] = pd.read_sql_query(
                        f'SELECT * FROM "{table}" WHERE Filename=?', conn, params=(name,)
                    )
            old.payload = encode(frames)
            old.save(conn, False)
            conn.execute("DELETE FROM _tdr_sources WHERE filename=?", (name,))
        if "_tdr_history_issues" in tables:
            # A replacement supersedes the active source, never a quarantined conflict.
            for alias in self.removed.keys() | self.added.keys():
                conn.execute(
                    """DELETE FROM _tdr_history_issues WHERE filename=?
                                AND reason IN ('missing_qc','source_has_no_qc','missing_source','unverified_source')""",
                    (alias,),
                )
        for ver in self.archive:
            ver.save(conn, False)
        for ver in self.added.values():
            ver.save(conn, True)

    def choose(self, candidates, skip):
        """Decide a complete group at once, independently of scan order."""
        batches = defaultdict(list)
        for version, path, worker in candidates:
            batches[version.trip[:2]].append((version, path, worker))
        for pair, items in batches.items():
            existing = [v for v in self.live.values() if v.trip[:2] == pair]
            group = existing + [item[0] for item in items]
            labels = ", ".join(f"{v.source_name} ({(v.sha256 or v.report_id)[:8]})" for v in group)
            if len(group) > 1 and (
                len(existing) > 1
                or not all(pair)
                or not all(v.trip[2] for v in group)
                or len({v.trip[2] for v in group}) != 1
            ):
                for _, path, _ in items:
                    skip(path, f"Cần đối chiếu tàu, chuyến và ATB của {labels}.")
                continue
            old = existing[0] if existing else None
            if len(group) > 1 and (
                not all(v.modified for v in group) or len({v.modified for v in group}) != len(group)
            ):
                for _, path, _ in items:
                    skip(path, f"Cần đối chiếu giờ lưu trong Excel của {labels}.")
                continue
            newest = max(group, key=lambda v: v.modified or "")
            for item, path, worker in items:
                if item is newest:
                    continue
                item.alias = item.source_name
                item.payload = encode(
                    {
                        book: worker._prepare_df_for_sqlite(frame)
                        for book, (frame, _, _) in worker._report_frames().items()
                    }
                )
                self.archive.append(item)
                skip(path, f"Bản cũ hơn {newest.source_name}. Giữ ngoài số liệu đang dùng.")
            if newest is old:
                continue
            worker = next(worker for item, _, worker in items if item is newest)
            new = self.new(newest.source_name, newest.sha256, newest.modified, newest.trip, old)
            self.replace(old, new)
            yield new, worker

    def stamp_summary(self, frame, qc):
        actual = set(qc["Filename"]) if "Filename" in qc else set()
        notes = statuses(frame.to_dict("records"), actual)
        for alias, reason in self.issues:
            if alias in self.removed or alias in self.added:
                continue
            message = issue_note(reason)
            if alias in notes:
                if reason == "source_has_no_qc":
                    notes[alias] = notes[alias].replace(NO_QC, "").strip()
                if message not in notes[alias]:
                    notes[alias] = (notes[alias] + " " + message).strip()
            else:
                for name in notes:
                    notes[name] += f" {alias}: {message}"
        frame[STATUS] = frame["Filename"].map(notes)

    def choices(self):
        groups = defaultdict(list)
        for v in self.live.values():
            if all(v.trip):
                groups[v.trip].append(v)
        result = []
        for trip, versions in groups.items():
            if len(versions) < 2:
                continue
            entries = sorted((v.alias, v.sha256, v.modified) for v in versions)
            identity = json.dumps([trip, entries, digest(self.root / DATABASE)]).encode()
            suggested = None
            stamps = {v.modified for v in versions}
            if None not in stamps and len(stamps) == len(versions):
                suggested = max(versions, key=lambda v: v.modified).alias
            result.append(
                {
                    "group": hashlib.sha256(identity).hexdigest(),
                    "aliases": [row[0] for row in entries],
                    "proposed": suggested,
                    "reports": [dict(filename=a, sha256=h, modified=m) for a, h, m in entries],
                }
            )
        return result

    def restore(self, report_id):
        """Select one archived revision explicitly. Never let Watch roll it back."""
        archived = self.retired[report_id]
        with closing(_connect(self.root)) as conn:
            archived.payload = conn.execute(
                "SELECT payload FROM _tdr_versions WHERE report_id=? AND active=0", (report_id,)
            ).fetchone()[0]
        frames = decode(archived)
        summary = frames[REPORTS[0][0]]
        if len(summary) != 1:
            raise ValueError("Bản lưu không có đúng một dòng tàu.")
        archived.trip = voyage(summary.iloc[0])
        matches = [v for v in self.live.values() if v.trip == archived.trip]
        if len(matches) != 1 or not all(archived.trip):
            raise ValueError("Không xác định duy nhất chuyến cần lấy lại.")
        old = matches[0]
        alias = self.new(archived.source_name, archived.sha256, archived.modified, archived.trip, old).alias
        archived.alias = alias
        for frame in frames.values():
            frame["Filename"] = alias
        self.replace(old, archived)
        return frames
