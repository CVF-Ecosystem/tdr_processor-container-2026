"""Review queue for desktop and Watch. The original Excel workbooks are read-only."""
from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

from utils.output_store import DATABASE, check_history, digest, output_lock
from utils.report_versions import EDIT_CONFLICT, Versions, _connect, _tables, gs_reports, saved_at, voyage
from utils.source_history import revision_differences
from utils.sqlite_uri import sqlite_uri

# Also needed when no report has yet been accepted. Never keep a second
# workbook or a copy of the calculated reports in this file.
INDEX = ".tdr-review.sqlite3"


def _sources(root):
    index = root / INDEX
    if not index.is_file():
        return []
    if index.is_symlink():
        raise OSError("Đường dẫn danh sách kiểm tra không hợp lệ.")
    with closing(sqlite3.connect(sqlite_uri(index, "?mode=ro"), uri=True)) as conn:
        return conn.execute("SELECT path, sha, reason, vessel, voyage FROM inputs ORDER BY rowid").fetchall()


def remember_import(root, scanned, rejected, identities, *, reports=(), new_reports=(), skipped=0):
    """Called under the output lock only after successful publication. Returns the items still to be checked."""
    try:
        if scanned or rejected:
            index = root / INDEX
            if index.is_symlink():
                raise OSError("Đường dẫn không hợp lệ.")
            with closing(sqlite3.connect(index)) as conn, conn:
                conn.execute("CREATE TABLE IF NOT EXISTS inputs(path TEXT PRIMARY KEY COLLATE NOCASE,"
                             "sha TEXT, reason TEXT, vessel TEXT, voyage TEXT, seen_at INTEGER)")
                if "seen_at" not in {column[1] for column in conn.execute("PRAGMA table_info(inputs)")}:
                    conn.execute("ALTER TABLE inputs ADD COLUMN seen_at INTEGER")
                conn.execute("CREATE TABLE IF NOT EXISTS last_batch(id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
                previous = conn.execute("SELECT data FROM last_batch WHERE id=1").fetchone()
                sequence = (json.loads(previous[0]).get("sequence", 0) if previous else 0) + 1
                # A report folder copied to another place leaves rows pointing at the old one.
                for path, sha in scanned.items():
                    for (old,) in conn.execute("SELECT path FROM inputs WHERE sha=?", (sha,)).fetchall() if sha else ():
                        if old.casefold() != str(path.resolve()).casefold() and not Path(old).is_file():
                            conn.execute("DELETE FROM inputs WHERE path=?", (old,))
                conn.executemany("INSERT OR REPLACE INTO inputs VALUES(?,?,?,?,?,?)", [
                    (str(path.resolve()), scanned.get(path), rejected.get(path, ""),
                     *(identities.get(path, ("", "")) if path in rejected else ("", "")), sequence)
                    for path in dict.fromkeys([*scanned, *rejected])
                ])
                conn.execute("CREATE TABLE IF NOT EXISTS accepted_reports(report_id TEXT PRIMARY KEY, seen_at INTEGER NOT NULL)")
                conn.executemany("INSERT OR IGNORE INTO accepted_reports VALUES (?, ?)",
                                 ((uid, sequence) for uid in new_reports))
                batch = dict(at=datetime.now().isoformat(timespec="seconds"), reports=list(reports), sequence=sequence,
                             processed=len(reports), skipped=skipped,
                             rejected=[str(path.resolve()) for path in rejected])
                conn.execute("INSERT OR REPLACE INTO last_batch VALUES(1, ?)", (json.dumps(batch),))
        return _issues(root), ""
    except (sqlite3.Error, OSError, ValueError):
        return None, "Chưa cập nhật được danh sách cần kiểm tra. Hãy chọn lại thư mục Excel."


def needs_check(report, issues):
    """Whether an imported report has figures, or another file of the same voyage, waiting in the list."""
    pair = voyage({"Vessel Name": report["vessel"], "Voyage": report["voyage"]})[:2]
    return any(
        row["id"] == "live:" + report["report_id"] or (
            row.get("conflict") and pair == voyage({"Vessel Name": row["vessel"], "Voyage": row["voyage"]})[:2])
        for row in issues
    )


def _pending_reason(text):
    return (text.replace("Missing required field: ", "Thiếu thông tin bắt buộc ")
            .replace("is not after ATB", "phải sau ATB")
            .replace("Sửa Excel rồi nhập lại hoặc chọn tệp trong ứng dụng để xác nhận.",
                     "Kiểm tra các mốc ghi trên báo cáo."))


def ignored_sources(root):
    if (root / INDEX).is_file():
        if (root / INDEX).is_symlink():
            raise OSError("Đường dẫn danh sách kiểm tra không hợp lệ.")
        with closing(sqlite3.connect(sqlite_uri(root / INDEX, "?mode=ro"), uri=True)) as conn:
            if "ignored_inputs" in _tables(conn):
                return {sha for sha, in conn.execute("SELECT sha FROM ignored_inputs")}
    return set()


def pending_sources(root, sources, registered, active_pairs):
    """Yield held inputs still eligible for a decision."""
    ignored = ignored_sources(root)
    accepted, observed = {}, {}
    if (root / INDEX).is_file():
        with closing(sqlite3.connect(sqlite_uri(root / INDEX, "?mode=ro"), uri=True)) as conn:
            if "accepted_reports" in _tables(conn):
                accepted = dict(conn.execute("SELECT report_id, seen_at FROM accepted_reports"))
                observed = dict(conn.execute("SELECT path, seen_at FROM inputs WHERE seen_at IS NOT NULL"))
    for path, sha, reason, vessel, number in sources:
        if not reason or (sha and (sha in registered or sha in ignored)):
            continue
        pair = voyage({"Vessel Name": vessel, "Voyage": number})[:2]
        matches = active_pairs.get(pair, set())
        if len(matches) == 1 and all(pair) and path in observed:
            current = next(iter(matches))
            if accepted.get(current, 0) > observed[path] and not Path(path).is_file():
                continue
        yield path, sha, reason, vessel, number


def _issues(root):
    sources = _sources(root)
    by_hash = {sha: path for path, sha, *_ in sources if sha and Path(path).is_file()}
    registered = set()
    active_pairs = defaultdict(set)
    issues = []
    if (root / DATABASE).is_file():
        with closing(_connect(root)) as conn:
            tables = _tables(conn)
            versions = {}
            if "_tdr_versions" in tables:
                for row in conn.execute("SELECT * FROM _tdr_versions"):
                    registered.add(row["sha256"])
                    if row["active"]:
                        versions[row["alias"]] = row
            qc = defaultdict(list)
            if "qc_productivity" in tables:
                for row in conn.execute("SELECT * FROM qc_productivity"):
                    qc[row["Filename"]].append(dict(row))
            gs = gs_reports(conn)
            summaries = conn.execute("SELECT * FROM vessel_summary") if "vessel_summary" in tables else []
            for raw in summaries:
                r = dict(raw)
                alias = r["Filename"]
                v = versions.get(alias)
                active_pairs[voyage(r)[:2]].add(v["report_id"] if v else alias)
                sha = v["sha256"] if v else ""
                path = by_hash.get(sha, "")
                common = dict(id="live:" + (v["report_id"] if v else alias),
                              filename=v["source_name"] if v else alias, path=path,
                              vessel=str(r.get("Vessel Name") or ""), voyage=str(r.get("Voyage") or ""))
                if r.get("Break Check"):
                    cells = re.findall(r"\b[A-Z]{1,3}[0-9]+\b", r["Break Check"])
                    location = "Break Time · " + (", ".join(cells) or "From, To, Total stop")
                    issues.append(dict(**common, scope="Giờ ngưng", location=location,
                                       reason=r["Break Check"],
                                       effect="Chưa tính Net tàu và KPI" if not r.get("Net Working (hrs)")
                                       else "Net tàu đang dùng tổng ghi trên báo cáo",
                                       hint="Đối chiếu giờ bắt đầu và kết thúc ngưng ở cột dỡ và xếp."))
                rows = qc[alias]
                if not rows and alias not in gs:
                    issues.append(dict(**common, scope="QC", location="Cranes Productivity",
                                       reason="Không có dòng cẩu QC trong dữ liệu đã đọc.",
                                       effect="Đã tính tàu, chưa tính QC",
                                       hint="Nếu thiếu bảng, bổ sung trong Excel rồi nhập lại."))
                problems = list(dict.fromkeys(x["QC Check"] for x in rows if x.get("QC Check")))
                if problems:
                    if len(problems) > 1:
                        problems = [s for s in problems if s != "Cẩu khác trong chuyến cần đối chiếu."]
                    issues.append(dict(**common, scope="QC", location="Cranes Productivity · Delay times record",
                                       reason=" · ".join(problems), effect="Đã tính tàu, chưa tính QC",
                                       hint="Đối chiếu mã cẩu, sản lượng và giờ ngưng của từng cẩu với ATD."))
    for path, sha, reason, vessel, number in pending_sources(root, sources, registered, active_pairs):
        key = hashlib.sha256((path + (sha or "")).encode()).hexdigest()
        pair = voyage({"Vessel Name": vessel, "Voyage": number})[:2]
        conflict = EDIT_CONFLICT in reason or (all(pair) and pair in active_pairs)
        issues.append(dict(id="pending:" + key, path=path, filename=Path(path).name,
                           scope="Tàu", voyage=number, vessel=vessel, conflict=conflict,
                           location="Bản đang dùng và Excel mới" if conflict else "Thông tin chuyến · Voyage, ATB, ATD",
                           reason=_pending_reason(reason), effect="Chưa nhập bản này",
                           hint=("So sánh Excel với báo cáo đang dùng trước khi thay."
                                 if conflict else "Đối chiếu số chuyến và ngày giờ. Nếu tệp hỏng, sửa tệp nguồn rồi chọn lại.")))
    return issues


def list_issues(root):
    root = Path(root).resolve()
    if not root.is_dir():
        return []
    with output_lock(root):
        return _issues(root)


def export_issues(root, path):
    from utils.issue_export import write_issues

    if Path(path).is_symlink():
        raise ValueError("Chọn tệp đích trực tiếp.")
    root, path = Path(root).resolve(), Path(path).resolve()
    with output_lock(root):
        if (root / "data_excel" in path.parents or path == root / "skipped_files_log.xlsx"
                or any(path.parent == Path(source).parent for source, *_ in _sources(root))):
            raise ValueError("Chọn nơi lưu riêng, ngoài thư mục Excel đầu vào và báo cáo của ứng dụng.")
        return write_issues(path, _issues(root), history=_correction_history(Versions(root, {})))


def _resolve(root, issue_id):
    row = next((r for r in _issues(root) if r["id"] == issue_id), None)
    if not row:
        raise ValueError("Báo cáo đã thay đổi. Hãy mở lại danh sách cần kiểm tra.")
    if not row["path"]:
        raise ValueError("Chọn lại tệp Excel gốc trong ứng dụng để xác minh nguồn trước khi sửa.")
    path = Path(row["path"])
    sha = next((sha for p, sha, *_ in _sources(root) if p == str(path)), None)
    if not sha or not path.is_file():
        raise ValueError("Chưa đọc được tệp gốc. Kiểm tra đường dẫn và chọn lại tệp Excel.")
    return row, path, sha


@contextmanager
def _workbook(path, sha, history):
    from utils.correction_cells import apply_edits

    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("Excel đã đổi sau lần nhập. Chọn lại tệp mới trước khi sửa.")
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), data_only=True, keep_links=False)
    except Exception as exc:
        raise ValueError("Không đọc được tệp Excel. Kiểm tra định dạng và sửa tệp nguồn.") from exc
    with closing(book):
        ws = book.active
        with closing(openpyxl.load_workbook(io.BytesIO(data), keep_links=False)) as original:
            ws._tdr_formulas = {c.coordinate: c.value for row in original.active for c in row if c.data_type == "f"}
        for change in history:
            apply_edits(ws, change["after"])
        yield book


def edit_fields(root, issue_id):
    from utils.correction_cells import fields

    root = Path(root).resolve()
    with output_lock(root):
        _, path, sha = _resolve(root, issue_id)
        versions = Versions(root, {})
        history = versions.trail_for(issue_id.removeprefix("live:"), sha)
    with _workbook(path, sha, history) as book:
        return fields(book.active)


def _current_for(versions, pair):
    if not all(pair):
        return None
    live = [ver for ver in versions.live.values() if ver.trip[:2] == pair]
    protected = versions.protected_pairs.get(pair)
    if protected and protected not in live:
        live.append(protected)
    return live[0] if len(live) == 1 else None


def compare_revision(root, issue_id):
    """Bind the decision to the displayed live revision and exact incoming bytes."""
    from report_processor import ReportProcessor
    from utils.correction_cells import fields

    root = Path(root).resolve()
    with output_lock(root):
        row, path, sha = _resolve(root, issue_id)
        if not row.get("conflict"):
            raise ValueError("Mục này không còn hai bản để đối chiếu.")
        versions = Versions(root, {})
        pair = voyage({"Vessel Name": row["vessel"], "Voyage": row["voyage"]})[:2]
        current = _current_for(versions, pair)
        if not current:
            raise ValueError("Không xác định được một bản đang dùng. Kiểm tra số chuyến và ATB trong Excel.")
        with _workbook(path, sha, versions.waiting.get(sha, [])) as book:
            values = {f["key"]: f for f in fields(book.active)}
            processor = ReportProcessor(input_dir=path.parent, output_dir=root)
            figures = []
            if processor._process_single_file(path, workbook=book):
                with closing(_connect(root)) as conn:
                    figures = revision_differences(conn, current.alias, processor._report_frames())
        edited = {cell: (edit.get("labels", {}).get(cell), value)
                  for edit in versions.trail(current.report_id) for cell, value in edit["after"].items()}
        differences = []
        for cell, (label, before) in edited.items():
            field = values.get(cell)
            after = "(không xác định trên Excel mới)"
            if field and (not label or label == field["label"]):
                after = field["value"] or "(trống)"
            name = f"{cell} · {label}" if label else cell
            differences.append(f"{name} · Đang dùng {before or '(trống)'} · Excel mới {after}")
        return dict(report_id=current.report_id, filename=current.source_name, edited=differences, figures=figures,
                    vessel=current.vessel, voyage=current.number, atb=current.trip[2],
                    modified=current.modified, incoming_modified=saved_at(path) or "")


def keep_current(root, issue_id, expected_id):
    root = Path(root).resolve()
    with output_lock(root):
        row, path, sha = _resolve(root, issue_id)
        pair = voyage({"Vessel Name": row["vessel"], "Voyage": row["voyage"]})[:2]
        current = _current_for(Versions(root, {}), pair)
        if not row.get("conflict") or not current or current.report_id != expected_id or digest(path) != sha:
            raise ValueError("Bản đang dùng hoặc Excel đã đổi. Hãy mở lại để đối chiếu.")
        with closing(sqlite3.connect(root / INDEX)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS ignored_inputs(sha TEXT PRIMARY KEY)")
            conn.execute("INSERT OR IGNORE INTO ignored_inputs VALUES (?)", (sha,))
        return "Đã giữ bản đang dùng. Excel này sẽ hiện lại nếu nội dung thay đổi."


def _correction_history(versions):
    rows = []
    live = {ver.report_id: ver for ver in versions.live.values()}
    for uid, saved in sorted(versions.edit_dates.items(), key=lambda item: item[1], reverse=True):
        version = live.get(uid) or versions.retired.get(uid)
        if not version:
            continue
        trail = versions.trail(uid)
        latest = trail[-1] if trail else {"before": {}, "after": {}}
        rows.append(dict(
            id=uid, filename=version.source_name, path="", vessel=version.vessel, voyage=version.number,
            saved=saved, active=uid in live, undoable=(
                uid in live and versions.edit_parents.get(uid) in versions.retired
            ), effect="Đang dùng" if uid in live else "Bản đã lưu",
            reason="\n".join(f"{cell} · {latest['before'][cell] or '(trống)'} → {value or '(trống)'}"
                             for cell, value in latest["after"].items()) or "Đã thay bằng Excel mới.",
        ))
    return rows


def correction_history(root):
    root = Path(root).resolve()
    with output_lock(root):
        return _correction_history(Versions(root, {}))


def undo_correction(root, current_id):
    from report_processor import ReportProcessor

    processor = ReportProcessor(output_dir=Path(root).resolve())
    processor.restore_report(None, previous_of=current_id)
    return "Đã lấy lại bản ngay trước lần sửa. Excel gốc được giữ nguyên."


def save_changes(root, issue_id, changes, *, replace_id=None):
    """Commit an explicit corrected revision through the standard atomic publisher."""
    from report_processor import ReportProcessor
    from utils.correction_cells import apply_edits, fields, vessel_cells

    root = Path(root).resolve()
    with output_lock(root):
        row, path, sha = _resolve(root, issue_id)
        _, hashes = check_history(root)
        versions = Versions(root, hashes)
        uid = issue_id.removeprefix("live:")
        old = next((v for v in versions.live.values() if v.report_id == uid), None)
        if issue_id.startswith("live:") and (not old or old.sha256 != sha):
            raise ValueError("Không xác nhận được bản đang dùng. Chọn lại Excel gốc trước khi sửa.")
        replacing_input = replace_id is not None
        if replacing_input:
            pair = voyage({"Vessel Name": row["vessel"], "Voyage": row["voyage"]})[:2]
            old = _current_for(versions, pair)
            if not row.get("conflict") or not old or old.report_id != replace_id:
                raise ValueError("Bản đang dùng đã đổi. Hãy mở lại để đối chiếu.")
        history = versions.trail_for(uid, sha)
        processor = ReportProcessor(input_dir=path.parent, output_dir=root)
        with _workbook(path, sha, history) as book:
            ws = book.active
            editable = {field["key"]: field for field in fields(ws)}
            values = {key: field["value"] for key, field in editable.items()}
            previous_pair = old.trip[:2] if old and not replacing_input else voyage({
                key: cell.value for key, cell in vessel_cells(ws).items()
            })[:2]
            if not changes.keys() <= values.keys():
                raise ValueError("Hãy chọn đúng ô cần sửa.")
            changes = {k: v for k, v in changes.items() if v != values[k]}
            if not changes and not replacing_input:
                raise ValueError("Chưa có thay đổi để lưu.")
            if changes:
                apply_edits(ws, changes)
            if not processor._process_single_file(path, workbook=book):
                reason = processor.last_processing_error or "Kiểm tra lại báo cáo."
                raise ValueError("Chưa lưu. " + _pending_reason(reason))
        confirmed = Versions.confirmation(old if not replacing_input else None, processor.review_issues)
        if processor.review_issues and not confirmed:
            raise ValueError("Chưa lưu. " + " ".join(processor.review_issues))
        if confirmed:
            processor.all_vessel_dfs[0]["Review Confirmed"] = confirmed
        summary = processor.all_vessel_dfs[0].iloc[0]
        trip = voyage(summary)
        if not all(trip):
            raise ValueError("Cần đủ tên tàu, số chuyến và ATB.")
        if replacing_input and trip[:2] != pair:
            raise ValueError("Excel mới có tên tàu hoặc số chuyến khác bản đang dùng. Cần đối chiếu trong Excel.")
        if issue_id.startswith("pending:") and not replacing_input and versions.other_calls(path.name, trip[:2]):
            raise ValueError("Tên tệp này đang dùng cho chuyến khác. Nhập lại tệp Excel để chọn sửa chuyến cũ hay là chuyến khác.")
        if row.get("conflict") and not replacing_input:
            raise ValueError("Cần đối chiếu và xác nhận chọn báo cáo mới trước khi lưu.")
        for pair in (previous_pair, trip[:2]):
            edited = versions.protected_pairs.get(pair)
            if edited is not None and edited is not old:
                raise ValueError(f"Cần đối chiếu với bản đã sửa trong ứng dụng của {edited.alias}.")
        for v in versions.live.values():
            if v is not old and v.trip[:2] == trip[:2]:
                raise ValueError("Đã có báo cáo cùng tàu và số chuyến. Kiểm tra số chuyến trước khi lưu.")
        modified = saved_at(path)
        if digest(path) != sha:
            raise ValueError("Excel vừa thay đổi. Chọn lại tệp mới để tránh ghi nhầm.")
        saved = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        new = versions.new(path.name, sha, modified, trip, old)
        new.web_detail = processor.all_vessel_dfs[0].attrs.get("web_detail")
        if old:
            new.alias = old.alias
        versions.replace(old, new)
        if changes:
            history.append(dict(saved=saved, previous_pair=previous_pair,
                                labels={key: editable[key]["label"] for key in changes},
                                before={key: values[key] for key in changes}, after=changes))
        versions.new_edits.append((new.report_id, old.report_id if old else None, saved,
                                   json.dumps(history, ensure_ascii=False)))
        processor.versions = versions
        processor.source_hashes[new.alias] = sha
        for group in processor._groups():
            for frame in group:
                if not frame.empty:
                    frame["Filename"] = new.alias
        processor._publish_reports(processor._report_frames())
        message = "Đã cập nhật chuyến và tính lại báo cáo. Excel gốc được giữ nguyên."
        try:
            remaining = [i["scope"] for i in _issues(root) if i["id"] == "live:" + new.report_id]
            if remaining:
                message += " Còn cần kiểm tra " + ", ".join(remaining) + "."
        except (sqlite3.Error, OSError):
            message += " Mở lại danh sách để xem các cảnh báo còn lại."
        return message
