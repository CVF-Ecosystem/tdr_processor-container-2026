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
from zipfile import BadZipFile, ZipFile

import pandas as pd

import config
from utils import plain_xml
from utils.output_store import DATABASE, REPORTS, digest
from utils.saved_edits import waiting
from utils.sqlite_uri import sqlite_uri

EDIT_CONFLICT = "Chuyến đã sửa trong ứng dụng."
STATUS = "TDR Status"
REVISION = "TDR Revision"
REVISION_DETAIL = "TDR Revision Detail"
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
        nodes = plain_xml.parse(raw).findall("{http://purl.org/dc/terms/}modified")
        if len(nodes) != 1:
            return None
        value = datetime.fromisoformat((nodes[0].text or "").strip().replace("Z", "+00:00"))
        if value.tzinfo is None:
            return None
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (BadZipFile, ValueError, plain_xml.ParseError, OSError, OverflowError, RuntimeError):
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
    return [dict(row) for row in conn.execute(f'SELECT * FROM "{table}"')]  # nosec B608 - fixed table names


def _unrecorded_id(row):
    """Name a report stored before revisions had ids, the same way on every read until its row changes."""
    return hashlib.sha256(json.dumps(row, sort_keys=True, default=str).encode()).hexdigest()[:32]


def _connect(root):
    conn = sqlite3.connect(sqlite_uri((Path(root) / DATABASE).resolve(), "?mode=ro&immutable=1"), uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def outdated_count(root):
    """Count active summaries, never archived payloads or empty QC fields."""
    if not (Path(root) / DATABASE).is_file():
        return 0
    with closing(_connect(root)) as conn:
        if "vessel_summary" not in _tables(conn):
            return 0
        columns = {r[1] for r in conn.execute("PRAGMA table_info(vessel_summary)")}
        if config.FORMULA_VERSION_COL not in columns:
            return conn.execute("SELECT COUNT(*) FROM vessel_summary").fetchone()[0]
        return conn.execute(
            f'SELECT COUNT(*) FROM vessel_summary WHERE "{config.FORMULA_VERSION_COL}" IS NOT ?',  # nosec B608 - fixed column
            (config.FORMULA_VERSION,),
        ).fetchone()[0]


def formula_notice(count):
    return (f"{count} chuyến tính theo cách cũ. Chọn lại các tệp Excel gốc để tính lại."
            if count else "")


def gs_only(detail):
    """The report lists hired GS equipment and no shore crane, so no QC figure is missing."""
    detail = json.loads(detail) if isinstance(detail, str) else detail or {}
    return detail.get("qcIssue") == "gs" and not detail.get("qc") and not detail.get("delays")


def gs_ids(conn):
    if "_tdr_web_detail" not in _tables(conn):
        return set()
    return {uid for uid, detail in conn.execute("SELECT report_id, detail FROM _tdr_web_detail") if gs_only(detail)}


def gs_reports(conn):
    """Aliases of the calls in use that only had GS. The owner confirmed these need no check."""
    ids = gs_ids(conn)
    return {alias for alias, uid in conn.execute(
        "SELECT alias, report_id FROM _tdr_versions WHERE active=1") if uid in ids} if ids else set()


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
        gs = gs_reports(conn)
        issues = []
        if "_tdr_history_issues" in tables:
            issues.extend(
                dict(filename=r[0], reason=issue_note(r[1]), report_id=r[0])
                for r in conn.execute("SELECT DISTINCT filename,reason FROM _tdr_history_issues")
                if r[0] not in gs or r[1] not in ("missing_qc", "source_has_no_qc")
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
        for name, reason in statuses(vessels, qc | gs).items():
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
    web_detail: str | None = None
    confirmed: str = ""
    vessel: str = ""
    number: str = ""
    restored: list | None = None  # Corrections kept from a store that was deleted.
    replaces: Version | None = None  # The call the user chose to correct with this Excel.

    @property
    def call(self):
        return f"{self.vessel} · {self.number}"

    def save(self, conn, active):
        # Keep details by revision, including archived revisions restored later.
        if self.web_detail is not None:
            conn.execute("CREATE TABLE IF NOT EXISTS _tdr_web_detail(report_id TEXT PRIMARY KEY, detail TEXT NOT NULL)")
            conn.execute("INSERT OR REPLACE INTO _tdr_web_detail VALUES (?,?)", (self.report_id, self.web_detail))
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
        self.edits = {}
        self.edit_parents = {}
        self.edit_dates = {}
        self.protected_pairs = {}
        self.new_edits = []
        self.gs = set()
        self.live = {}
        self.outdated = set()
        self.retired = {}
        self.added = {}
        self.removed = {}
        self.archive = []
        self.messages = []
        self.issues = []
        self.root = root
        self.waiting = waiting(root)
        if not (root / DATABASE).exists():
            return
        with closing(_connect(root)) as conn:
            tables = _tables(conn)
            self.gs = gs_ids(conn)
            if "_tdr_history_issues" in tables:
                self.issues = list(conn.execute("SELECT DISTINCT filename,reason FROM _tdr_history_issues"))
            if "_tdr_edits" in tables:
                for uid, parent, saved, changes in conn.execute(
                    "SELECT report_id, previous_id, saved, changes FROM _tdr_edits"
                ):
                    self.edits[uid] = changes
                    self.edit_parents[uid] = parent
                    self.edit_dates[uid] = saved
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
                ver = records.get(alias) or Version(alias, _unrecorded_id(row), alias, hashes.get(alias), None, ())
                ver.trip = voyage(row)
                ver.confirmed = row.get("Review Confirmed") or ""
                ver.vessel = str(row.get("Vessel Name") or "")
                ver.number = str(row.get("Voyage") or "")
                if row.get(config.FORMULA_VERSION_COL) != config.FORMULA_VERSION:
                    self.outdated.add(alias)
                if alias in self.live:
                    raise ValueError("Nhiều báo cáo dùng chung mã. Cần đối chiếu lịch sử.")
                self.live[alias] = ver
                if self.trail(ver.report_id):
                    self.protected_pairs[ver.trip[:2]] = ver
                    # Revisions carry the full edit trail. Older app versions only
                    # stored changed cell addresses, so recover those pairs from snapshots.
                    uid = ver.report_id
                    for change in reversed(json.loads(self.edits[uid])):
                        uid = self.edit_parents.get(uid)
                        pair = change.get("previous_pair")
                        if pair is None and uid in self.retired:
                            payload, = conn.execute(
                                "SELECT payload FROM _tdr_versions WHERE report_id=?", (uid,)
                            ).fetchone()
                            frame = json.loads(payload)[config.VESSEL_MASTER_FILE]
                            pair = voyage(dict(zip(frame["columns"], frame["data"][0])))[:2]
                        if pair and all(pair):
                            self.protected_pairs[tuple(pair)] = ver

    def trail(self, report_id):
        return json.loads(self.edits.get(report_id, "[]"))

    def trail_for(self, report_id, sha):
        """Edits of a report, or those kept for this Excel when its store was deleted."""
        return self.trail(report_id) or list(self.waiting.get(sha, ()))

    def other_calls(self, name, pair):
        """Calls in use under this file name, when none of them is the one now written in the Excel.

        Correcting a ship or voyage and reusing a file name look the same, so only the user can tell.
        """
        owners = [v for v in self.live.values() if v.source_name == name]
        return [] if pair in self.protected_pairs or any(v.trip[:2] == pair for v in owners) else owners

    @staticmethod
    def confirmation(version, reasons):
        if version and reasons and all(reason in version.confirmed for reason in reasons):
            return " ".join(reasons)
        return ""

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
                        f'SELECT * FROM "{table}" WHERE Filename=?', conn, params=(name,)  # nosec B608 - from REPORTS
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
        if self.new_edits:
            conn.execute("""CREATE TABLE IF NOT EXISTS _tdr_edits(
                report_id TEXT PRIMARY KEY, previous_id TEXT, saved TEXT NOT NULL,
                changes TEXT NOT NULL)""")
            conn.executemany("INSERT INTO _tdr_edits VALUES (?,?,?,?)", self.new_edits)
        for ver in self.archive:
            ver.save(conn, False)
        for ver in self.added.values():
            ver.save(conn, True)

    def choose(self, candidates, skip):
        """Decide a complete group at once, independently of scan order."""
        batches = defaultdict(list)
        for version, path, worker in candidates:
            if version.replaces:
                yield self.supersede(version.replaces, version), worker
                continue
            edited = self.protected_pairs.get(version.trip[:2])
            if edited:
                skip(path, f"Cần đối chiếu với {edited.alias}. {EDIT_CONFLICT} "
                     "Giữ nguyên bản sửa, chưa nhập Excel này.", needs_review=True)
                continue
            batches[version.trip[:2]].append((version, path, worker))
        for pair, items in batches.items():
            existing = [v for v in self.live.values() if v.trip[:2] == pair]
            for edited in [item for item in items if item[0].restored]:
                # A correction is only set aside for another file by the user, never by save time alone.
                rivals = [v for v in [*existing, *(item[0] for item in items)] if v is not edited[0]
                          and not (v.modified and edited[0].modified and v.modified < edited[0].modified)]
                held = [edited] if any(v in rivals for v in existing) else [i for i in items if i[0] in rivals]
                for item in held:
                    other = rivals[0] if item is edited else edited[0]
                    skip(item[1], f"Cần đối chiếu với {other.source_name}. {EDIT_CONFLICT} "
                         "Chưa nhập Excel này.", needs_review=True)
                items = [item for item in items if item not in held]
            if not items:
                continue
            group = existing + [item[0] for item in items]
            labels = ", ".join(f"{v.source_name} ({(v.sha256 or v.report_id)[:8]})" for v in group)
            # The report is typed by hand: a file corrected in Excel and imported again replaces itself.
            own = self.own_revision(existing, items)
            if own:
                existing, group = [own], [own, items[0][0]]
            if len(group) > 1 and not own and (
                len(existing) > 1
                or not all(pair)
                or not all(v.trip[2] for v in group)
                or len({v.trip[2] for v in group}) != 1
            ):
                for _, path, _ in items:
                    skip(path, f"Cần đối chiếu tàu, chuyến và ATB của {labels}.")
                continue
            old = existing[0] if existing else None
            if len(group) > 1 and not own and (
                not all(v.modified for v in group) or len({v.modified for v in group}) != len(group)
            ):
                for _, path, _ in items:
                    skip(path, f"Cần đối chiếu giờ lưu trong Excel của {labels}.")
                continue
            newest = items[0][0] if own else max(group, key=lambda v: v.modified or "")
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
                item.web_detail = worker.all_vessel_dfs[0].attrs.get("web_detail")
                self.archive.append(item)
                skip(path, f"Bản cũ hơn {newest.source_name}. Giữ ngoài số liệu đang dùng.")
            if newest is old:
                continue
            worker = next(worker for item, _, worker in items if item is newest)
            new = self.supersede(old, newest)
            if newest.restored:
                self.new_edits.append((new.report_id, None, newest.restored[-1].get("saved") or "",
                                       json.dumps(newest.restored, ensure_ascii=False)))
                self.messages.append(f"Đã lấy lại các ô đã sửa của {new.alias}.")
            yield new, worker

    @staticmethod
    def own_revision(existing, items):
        """The report in use that came from this very file name, unless the incoming Excel is the older one."""
        incoming = items[0][0]
        same = [v for v in existing if v.source_name == incoming.source_name]
        if len(items) != 1 or len(same) != 1 or (
                same[0].modified and incoming.modified and incoming.modified < same[0].modified):
            return None
        return same[0]

    def supersede(self, old, newest):
        new = self.new(newest.source_name, newest.sha256, newest.modified, newest.trip, old)
        self.replace(old, new)
        if old and not newest.restored:
            # Listed in the edit history, where the previous report can be taken back.
            self.new_edits.append((new.report_id, old.report_id,
                                   datetime.now(timezone.utc).isoformat(timespec="microseconds"), "[]"))
        return new

    def stamp_summary(self, frame, qc):
        actual = set(qc["Filename"]) if "Filename" in qc else set()
        current = {**{a: v for a, v in self.live.items() if a not in self.removed}, **self.added}
        gs = {a for a, v in current.items()
              if (gs_only(v.web_detail) if v.web_detail else v.report_id in self.gs)}
        notes = statuses(frame.to_dict("records"), actual | gs)
        for alias, reason in self.issues:
            if alias in self.removed or alias in self.added or (
                    alias in gs and reason in ("missing_qc", "source_has_no_qc")):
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
        stored = dict(self.edits)
        stored.update((edit[0], edit[-1]) for edit in self.new_edits)
        revisions, details = {}, {}
        for alias, version in {**self.live, **self.added}.items():
            trail = json.loads(stored.get(version.report_id, "[]"))
            original, edited, labels = {}, {}, {}
            for change in trail:
                for cell, value in change["after"].items():
                    original.setdefault(cell, change["before"][cell])
                    edited[cell] = value
                labels.update(change.get("labels", {}))
            if edited:
                revisions[alias] = "Sửa tay · " + ", ".join(edited)
                details[alias] = trail[-1]["saved"] + " · " + "; ".join(
                    f"{cell} {labels.get(cell, '')}: {original[cell] or '(trống)'} → {value or '(trống)'}"
                    for cell, value in edited.items()
                )
        frame[REVISION] = frame["Filename"].map(revisions).fillna("")
        frame[REVISION_DETAIL] = frame["Filename"].map(details).fillna("")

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

    def restore(self, report_id, *, previous_of=None):
        """Select one archived revision explicitly. Never let Watch roll it back."""
        archived = self.retired.get(report_id)
        if not archived:
            raise ValueError("Không tìm thấy bản đã lưu để khôi phục.")
        with closing(_connect(self.root)) as conn:
            archived.payload = conn.execute(
                "SELECT payload FROM _tdr_versions WHERE report_id=? AND active=0", (report_id,)
            ).fetchone()[0]
        frames = decode(archived)
        summary = frames[REPORTS[0][0]]
        if len(summary) != 1:
            raise ValueError("Bản lưu không có đúng một dòng tàu.")
        archived.trip = voyage(summary.iloc[0])
        if previous_of:
            matches = [v for v in self.live.values() if v.report_id == previous_of]
            if self.edit_parents.get(previous_of) != report_id:
                raise ValueError("Bản đang dùng đã đổi. Hãy mở lại lịch sử sửa.")
        else:
            matches = [v for v in self.live.values() if v.trip == archived.trip]
        if len(matches) != 1 or not all(archived.trip):
            raise ValueError("Không xác định duy nhất chuyến cần lấy lại.")
        old = matches[0]
        protected = self.protected_pairs.get(archived.trip[:2])
        if previous_of and ((protected and protected is not old) or
                            any(v is not old and v.trip[:2] == archived.trip[:2] for v in self.live.values())):
            raise ValueError("Chuyến của bản đã lưu đang có báo cáo khác. Cần đối chiếu trước khi lấy lại.")
        alias = self.new(archived.source_name, archived.sha256, archived.modified, archived.trip, old).alias
        archived.alias = alias
        for frame in frames.values():
            frame["Filename"] = alias
        self.replace(old, archived)
        return frames
