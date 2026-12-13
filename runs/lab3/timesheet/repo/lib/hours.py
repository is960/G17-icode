"""hours：工时记录的记录、删除、按范围查询、CSV 导入导出（FR-006~FR-010）。"""
from __future__ import annotations

import csv
import io
import re
import sys
from datetime import timedelta
from pathlib import Path

from . import employees, store
from .store import AppError

_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def _time_minutes(value: str) -> int:
    if not _TIME_RE.match(value):
        raise AppError(f"invalid time {value}", 2)
    t = store.parse_time(value)
    return t.hour * 60 + t.minute


def _raw_minutes(start: int, end: int) -> int:
    raw = end - start
    if raw <= 0:
        raw += 1440
    return raw


def _entry_span(entry: dict):
    d = store.parse_date(entry["date"])
    sm = _time_minutes(entry["start"])
    em = _time_minutes(entry["end"])
    start = d + timedelta(minutes=sm)
    return start, start + timedelta(minutes=_raw_minutes(sm, em))


def _next_id(entries: list) -> int:
    return 1 + max((e["id"] for e in entries), default=0)


def _find_overlap(entries: list, employee_id: str, start, end):
    best = None
    for e in entries:
        if e["employee"] != employee_id:
            continue
        es, ee = _entry_span(e)
        if start < ee and es < end and (best is None or e["id"] < best):
            best = e["id"]
    return best


def log_entry(db: dict, employee_id: str, code: str, date: str, start: str, end: str, note: str | None) -> str:
    d = store.parse_date(date)
    sm = _time_minutes(start)
    em = _time_minutes(end)
    if sm == em:
        raise AppError("zero duration", 2)
    employees.get_employee(db, employee_id)
    project = employees.get_project(db, code)
    if project["status"] == "closed":
        raise AppError(f"project {code} is closed", 4)
    raw = _raw_minutes(sm, em)
    if raw > 720:
        raise AppError("entry longer than 12 hours", 4)
    entries = db.setdefault("entries", [])
    start_dt = d + timedelta(minutes=sm)
    hit = _find_overlap(entries, employee_id, start_dt, start_dt + timedelta(minutes=raw))
    if hit is not None:
        raise AppError(f"overlaps entry #{hit}", 4)
    minutes = store.round_minutes(raw)
    entry = {"id": _next_id(entries), "employee": employee_id, "project": code,
             "date": date, "start": start, "end": end, "note": note, "minutes": minutes}
    entries.append(entry)
    return f"Logged #{entry['id']} ({store.format_duration(minutes)})"


def delete_entry(db: dict, entry_id: str) -> str:
    if not (entry_id.isdigit() and int(entry_id) > 0):
        raise AppError(f"invalid entry {entry_id}", 2)
    n = int(entry_id)
    entries = db.setdefault("entries", [])
    for i, e in enumerate(entries):
        if e["id"] == n:
            del entries[i]
            return f"Deleted #{n}"
    raise AppError(f"entry {n} not found", 3)


def _range_db(db: dict, from_date: str | None, to_date: str | None):
    frm = store.parse_date(from_date) if from_date else None
    to = store.parse_date(to_date) if to_date else None
    if frm is not None and to is not None and frm > to:
        raise AppError("invalid range", 2)
    entries = db.setdefault("entries", [])
    rows = [e for e in entries
            if (not from_date or e["date"] >= from_date)
            and (not to_date or e["date"] <= to_date)]
    rows.sort(key=lambda e: (e["date"], e["start"], e["id"]))
    return rows


def entries_in_range(db: dict, employee_id: str, from_date: str | None, to_date: str | None) -> list[str]:
    employees.get_employee(db, employee_id)
    rows = _range_db(db, from_date, to_date)
    rows = [e for e in rows if e["employee"] == employee_id]
    if not rows:
        return ["No entries"]
    out = []
    for e in rows:
        sm = _time_minutes(e["start"])
        em = _time_minutes(e["end"])
        end_s = e["end"] if em > sm else e["end"] + "+1"
        out.append(f"#{e['id']}  {e['date']}  {e['start']}-{end_s}  {e['project']}  "
                   f"{store.format_duration(e['minutes'])}")
    return out


def _row_problem(db: dict, entries: list, row: list) -> str | None:
    if len(row) != 6:
        return "wrong number of fields"
    emp, proj, date, start, end, _ = row
    if emp not in db.setdefault("employees", {}):
        return "unknown employee"
    project = db.setdefault("projects", {}).get(proj)
    if project is None:
        return "unknown project"
    try:
        d = store.parse_date(date)
    except AppError:
        return "invalid date"
    try:
        sm, em = _time_minutes(start), _time_minutes(end)
    except AppError:
        return "invalid time"
    if sm == em:
        return "zero duration"
    if project["status"] == "closed":
        return "project closed"
    raw = _raw_minutes(sm, em)
    if raw > 720:
        return "longer than 12 hours"
    start_dt = d + timedelta(minutes=sm)
    hit = _find_overlap(entries, emp, start_dt, start_dt + timedelta(minutes=raw))
    return None if hit is None else f"overlaps entry #{hit}"


def import_csv(db: dict, path: str) -> list[str]:
    p = Path(path)
    if not p.is_file():
        raise AppError(f"file not found: {path}", 3)
    reader = csv.reader(io.StringIO(p.read_text(encoding="utf-8")))
    if next(reader, None) != ["employee", "project", "date", "start", "end", "note"]:
        raise AppError("bad header", 2)
    entries = db.setdefault("entries", [])
    imported = skipped = 0
    for row in reader:
        if not row or (len(row) == 1 and not row[0].strip()):
            continue
        reason = _row_problem(db, entries, row)
        if reason is None:
            emp, proj, date, start, end, note = row
            sm, em = _time_minutes(start), _time_minutes(end)
            entries.append({"id": _next_id(entries), "employee": emp, "project": proj,
                            "date": date, "start": start, "end": end, "note": note or None,
                            "minutes": store.round_minutes(_raw_minutes(sm, em))})
            imported += 1
        else:
            print(f"line {reader.line_num}: {reason}", file=sys.stderr)
            skipped += 1
    word = "entry" if imported == 1 else "entries"
    return [f"Imported {imported} {word}, skipped {skipped}"]


def export_csv(db: dict, path: str, from_date: str | None, to_date: str | None) -> list[str]:
    rows = _range_db(db, from_date, to_date)
    lines = ["id,employee,project,date,start,end,minutes"]
    for e in rows:
        lines.append(f"{e['id']},{e['employee']},{e['project']},{e['date']},"
                     f"{e['start']},{e['end']},{e['minutes']}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    n = len(rows)
    return [f"Exported {n} entry" if n == 1 else f"Exported {n} entries"]
