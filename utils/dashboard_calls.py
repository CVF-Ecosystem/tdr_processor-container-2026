"""Read the four G3 dashboard pages from one published report generation."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime
import hashlib
import json
from math import isfinite
from pathlib import Path
import re
import sqlite3

import pandas as pd

import config
from utils.corrections import INDEX, _pending_reason, pending_sources
from utils.report_versions import voyage as voyage_identity, REVISION, REVISION_DETAIL
from utils.qc_times import crane_key
from utils.report_review import date_checks
from utils.report_versions import NO_QC, REVIEW, _tables, gs_only
from utils.sqlite_uri import sqlite_uri

_NUMBERS = {
    "stay": "Portstay (hrs)", "gross": "Gross Working (hrs)", "stop": "Break time (hrs)",
    "net": "Net Working (hrs)", "conts": "Grand Total Conts", "teu": "Grand Total TEUs",
    "vmph": "Vessel Moves/Portstay Hour", "gmph": "Vessel Moves/Gross Hour",
    "nmph": "Vessel Moves/Net Hour",
}
_OPS = {config.OP_DISCHARGE: "dis", config.OP_LOADING: "load", config.OP_SHIFTING_DIS: "shift",
        config.OP_SHIFTING_LOAD: "shift", "Imp": "dis", "Exp": "load"}
_MISSING = {
    "gs": ("Thiết bị GS", "Báo cáo ghi thiết bị GS. Chưa tính vào năng suất QC cảng."),
    "empty": ("Không có bảng QC", "Không tìm thấy bảng CRANES PRODUCTIVITY trong Excel."),
    "unread": ("Kiểm tra bảng QC", "Chưa đọc được dòng cẩu. Kiểm tra bảng CRANES PRODUCTIVITY."),
}


def _num(value):
    try:
        n = float(value)
        return n if isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _text(value):
    return "" if pd.isna(value) else str(value).strip()


def _iso(value):
    stamp = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(stamp) else stamp.isoformat(timespec="seconds")


def _basename(name):
    return str(name or "").replace("\\", "/").rsplit("/", 1)[-1]


def _group(frame):
    result = defaultdict(list)
    for row in frame.to_dict("records"):
        name = _text(row.get("Filename"))
        if name:
            result[name].append(row)
    return result


def _cargo(rows):
    # Wide reports include per-port movements and a Grand Total row.
    data = None
    for row in rows:
        op = _OPS.get(_text(row.get("OperationType")))
        if not op:
            continue
        for col, value in row.items():
            match = re.fullmatch(r"(Full|Laden|Empty)(?: [^_]+)?_(20|40|45)", col.strip().rstrip('"″'), re.I)
            if not match or pd.isna(value):
                continue
            n = _num(value)
            if n is None or n < 0 or not n.is_integer():
                return None
            if data is None:
                data = {k: {"full": [0, 0, 0], "empty": [0, 0, 0]} for k in ("dis", "load", "shift")}
            status = "empty" if match[1].lower() == "empty" else "full"
            data[op][status][("20", "40", "45").index(match[2])] += int(n)
    return data


def read_only(path):
    # A closed WAL-mode database must not acquire -wal or -shm files on open.
    uri = sqlite_uri(path.resolve(), "?mode=ro")
    if not any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal")):
        uri += "&immutable=1"
    return sqlite3.connect(uri, uri=True)


def _revisions(db):
    versions, details, known = {}, {}, set()
    if db.is_file():
        with closing(read_only(db)) as conn:
            tables = _tables(conn)
            if "_tdr_versions" in tables:
                for uid, alias, name, sha, active in conn.execute(
                    "SELECT report_id,alias,source_name,sha256,active FROM _tdr_versions"
                ):
                    if sha:
                        known.add(sha)
                    if active:
                        versions[alias] = (uid, name)
                if "_tdr_web_detail" in tables:
                    details = {uid: json.loads(detail) for uid, detail in conn.execute(
                        "SELECT report_id, detail FROM _tdr_web_detail JOIN _tdr_versions USING(report_id) WHERE active=1"
                    )}
    return versions, details, known


def _pending(root, known, active, active_pairs):
    index = root / INDEX
    if not index.is_file() or index.is_symlink():
        return [], None
    held, batch = {}, None
    with closing(read_only(index)) as conn:
        tables = _tables(conn)
        if "inputs" in tables:
            sources = conn.execute(
                "SELECT path,sha,reason,vessel,voyage FROM inputs WHERE reason != '' ORDER BY rowid"
            )
            for path, sha, reason, ship, voyage in pending_sources(root, sources, known, active_pairs):
                # Diagnostics can contain local paths. Only send the file name.
                message = _pending_reason(reason)
                if re.search(r"[a-zA-Z]:[\\/]|\\\\|/(?:home|tmp|mnt|Users)/", message):
                    message = "Không đọc được tệp. Xem chi tiết trong ứng dụng TDR."
                held[path] = dict(ship=" · ".join(filter(None, (ship, voyage))), file=_basename(path),
                                  reason=message, next="Mở Cần kiểm tra trong ứng dụng TDR để đối chiếu.")
        if "last_batch" in tables:
            row = conn.execute("SELECT data FROM last_batch WHERE id=1").fetchone()
            if row:
                batch = json.loads(row[0])
                batch["reports"] = [active[uid] for uid in batch["reports"] if uid in active]
                batch["held"] = [held[p] for p in batch.pop("rejected") if p in held]
    return list(held.values()), batch


def _legacy_detail(qc, delays):
    # Old stores cannot prove how overlapping stops were reconciled. Do not
    # tell the browser that missing detail means a zero-hour stop.
    rows, stops = [], []
    for row in qc:
        rows.append(dict(crane=crane_key(_text(row.get("QC No."))), conts=_num(row.get("Total Conts")),
                         gross=_num(row.get("Gross working (hrs)")),
                         review=_text(row.get("QC Check")) or "Cần đọc lại Excel để đối chiếu giờ cẩu.",
                         net=None, driving=None, excluded=None, allStopped=None))
    for d in delays:
        m = re.fullmatch(r"Stop\s*-?\s*([123])", _text(d.get("Stop Category")), re.I)
        hours = _num(d.get("Duration (hrs)"))
        stops.append(dict(crane=crane_key(_text(d.get("QC No."))), group=int(m[1]) if m else None,
                          kind=_text(d.get("Error Type")), hours=hours if hours is not None and hours >= 0 else None))
    return dict(qc=rows, delays=stops, breaks=None, qcIssue="" if rows else "unread")


def build_calls(db, vessels, qc, delays, cargo, warnings, invalid, report_id):
    versions, details, known = _revisions(db)
    cranes, events, goods = _group(qc), _group(delays), _group(cargo)
    by_file = defaultdict(list)
    for item in warnings:
        by_file[item.get("filename")].append(item["reason"])
    calls, active, held, ships = [], {}, [], {}
    for item in invalid:
        held.append(dict(ship=f"{item['vessel']} · {item['voyage']}", file=_basename(item["filename"]),
                         reason=" ".join(f"{x['field']} {x['value']} {x['reason']}." for x in item["issues"]), next="Kiểm tra ngày giờ trong Excel."))
        by_file.pop(item["filename"], None)
    active_pairs = defaultdict(set)
    for pos, row in enumerate(vessels.to_dict("records")):
        alias = _text(row.get("Filename"))
        uid, source = versions.get(alias, (None, alias))
        active_pairs[voyage_identity(row)[:2]].add(uid or alias)
        name, voyage = _text(row.get("Vessel Name")), _text(row.get("Voyage"))
        atb, atd = _iso(row.get("ATB")), _iso(row.get("ATD"))
        if not atb or not atd:
            held.append(dict(ship=f"{name} · {voyage}", file=_basename(source),
                             reason="Thiếu hoặc sai giờ " + ("cập cầu (ATB)." if not atb else "rời cầu (ATD)."),
                             next="Kiểm tra lại Excel."))
            by_file.pop(alias, None)
            continue
        key = report_id(row) or hashlib.sha256(f"{pos}|{name}|{voyage}|{atb}".encode()).hexdigest()
        if uid:
            active[uid] = key
        flags = []
        def flag(kind, title, text):
            flags.append(dict(kind=kind, text=title, detail=text))

        detail = details.get(uid)
        if detail is None:
            detail = _legacy_detail(cranes[alias], events[alias])
            flag("history", "Thiếu chi tiết", "Chọn lại Excel gốc để cập nhật chi tiết giờ ngưng và QC.")
        if not detail["qc"] and not gs_only(detail):
            flag("missing_qc", *_MISSING.get(detail["qcIssue"], _MISSING["unread"]))
        elif detail["qc"]:
            reasons = list(dict.fromkeys(q["review"] for q in detail["qc"] if q["review"]))
            if {d["crane"] for d in detail["delays"]} - {q["crane"] for q in detail["qc"]}:
                reasons.append("Có giờ ngưng chưa ghép được với cẩu.")
            if reasons:
                flag("qc", "Kiểm tra năng suất QC", " ".join(reasons))
        for message in by_file.pop(alias, []):
            if REVIEW in message:
                flag("revision", "Kiểm tra số chuyến", message)
            elif message != NO_QC or detail["qc"]:
                flag("history", "Tổng tạm tính", message)
        if not _text(row.get("Review Confirmed")):
            checks = date_checks(row)
            if checks:
                flag("date", "Kiểm tra ngày giờ", " ".join(checks))
        numbers = {k: _num(row.get(col)) for k, col in _NUMBERS.items()}
        if "Break time (hrs)" not in row:
            numbers["stop"] = _num(row.get("Break Time (hrs)"))
        if not numbers["net"] or numbers["net"] < 0:
            numbers["net"] = numbers["nmph"] = None
        issue = _text(row.get("Break Check"))
        breaks, stop = detail["breaks"], numbers["stop"]
        if issue:
            flag("break", "Kiểm tra giờ ngưng", issue)
        elif breaks is not None and stop is not None and (
            any(x["hours"] is None for x in breaks) or abs(sum(x["hours"] for x in breaks) - stop) > .05
        ):
            flag("break", "Kiểm tra giờ ngưng", "Tổng theo từng lần ngưng khác số giờ trên báo cáo.")
        why, hours = _text(row.get("Wait Reason")), _num(row.get("Wait (hrs)"))
        wait = dict(hours=hours, why=why, short=why) if why and hours and hours > 0 else None
        ship_key = ships.setdefault("".join(name.split()).casefold(), name)
        calls.append(dict(id=key, reportId=key, name=name, voyage=voyage, shipKey=ship_key,
                          correction=_text(row.get(REVISION)), correctionDetail=_text(row.get(REVISION_DETAIL)),
                          source=_basename(source), atb=atb, atd=atd, op=_text(row.get("Operator")),
                          berth=_text(row.get("Berth")), flags=flags, wait=wait, cargo=_cargo(goods[alias]),
                          craneCount=len(detail["qc"]) or None, **numbers, **detail))

    for alias, reasons in by_file.items():
        held.append(dict(ship="Hồ sơ cần đối chiếu", file=_basename(alias), reason=" ".join(reasons),
                         next="Kiểm tra lịch sử trong ứng dụng TDR."))
    pending, last = _pending(db.parent, known, active, active_pairs)
    return dict(calls=calls, held=held + pending, lastBatch=last, version=config.APP_VERSION,
                readAt=datetime.now().isoformat(timespec="seconds"))
