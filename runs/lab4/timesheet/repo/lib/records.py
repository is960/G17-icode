"""records：工时记录的记录、删除、列出、CSV 导入导出（FR-006~FR-010）。"""
from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

from . import store
from .errors import (
    ValidationError,
    NotFoundError,
    BusinessError,
    parse_date,
    parse_time,
    check_id,
    check_project_code,
)

HEADER = "employee,project,date,start,end,note"


def _to_minutes(t: str) -> int:
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def _raw_minutes(date_s: str, start_s: str, end_s: str) -> int:
    sm = _to_minutes(start_s)
    em = _to_minutes(end_s)
    if em == sm:
        raise ValidationError("zero duration")
    if em < sm:
        em += 1440
    return em - sm


def _abs_range(entry: dict):
    base = datetime.strptime(entry["date"], "%Y-%m-%d").date().toordinal() * 1440
    sm = _to_minutes(entry["start"])
    em = _to_minutes(entry["end"])
    if em <= sm:
        em += 1440
    return (base + sm, base + em)


def _overlaps(a, b) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _overlap_id(rng, employee_id, entries) -> int | None:
    best = None
    for e in entries:
        if e["employee"] == employee_id and _overlaps(rng, _abs_range(e)):
            if best is None or e["id"] < best:
                best = e["id"]
    return best


def add_entry(db: dict, employee_id: str, project_code: str, date_s: str, start_s: str, end_s: str, note: str) -> str:
    check_id(employee_id)
    check_project_code(project_code)
    parse_date(date_s)
    parse_time(start_s)
    parse_time(end_s)
    raw = _raw_minutes(date_s, start_s, end_s)
    employees = db.setdefault("employees", {})
    if employee_id not in employees:
        raise NotFoundError(f"employee {employee_id} not found")
    projects = db.setdefault("projects", {})
    if project_code not in projects:
        raise NotFoundError(f"project {project_code} not found")
    if projects[project_code]["closed"]:
        raise BusinessError(f"project {project_code} is closed")
    if raw > 720:
        raise BusinessError("entry longer than 12 hours")
    entries = db.setdefault("entries", [])
    eid = _overlap_id(_abs_range({"date": date_s, "start": start_s, "end": end_s}), employee_id, entries)
    if eid is not None:
        raise BusinessError(f"overlaps entry #{eid}")
    entry_id = store.next_id(db)
    entries.append({"id": entry_id, "employee": employee_id, "project": project_code,
                    "date": date_s, "start": start_s, "end": end_s, "note": note})
    return f"Logged #{entry_id} ({store.fmt_hours(store.round_minutes(raw))})"


def delete_entry(db: dict, entry_id: str) -> str:
    try:
        eid = int(entry_id)
    except ValueError:
        raise ValidationError(f"invalid entry {entry_id}")
    if eid <= 0:
        raise ValidationError(f"invalid entry {entry_id}")
    entries = db.setdefault("entries", [])
    for i, e in enumerate(entries):
        if e["id"] == eid:
            entries.pop(i)
            return f"Deleted #{eid}"
    raise NotFoundError(f"entry {eid} not found")


def _select(db: dict, employee_id: str, dfrom: str | None, dto: str | None) -> list[dict]:
    check_id(employee_id)
    if dfrom is not None:
        parse_date(dfrom)
    if dto is not None:
        parse_date(dto)
    if employee_id not in db.setdefault("employees", {}):
        raise NotFoundError(f"employee {employee_id} not found")
    if dfrom and dto and dfrom > dto:
        raise ValidationError("invalid range")
    entries = db.setdefault("entries", [])
    sel = [e for e in entries if e["employee"] == employee_id
           and (not dfrom or e["date"] >= dfrom) and (not dto or e["date"] <= dto)]
    sel.sort(key=lambda e: (e["date"], _to_minutes(e["start"]), e["id"]))
    return sel


def list_entries(db: dict, employee_id: str, dfrom: str | None, dto: str | None) -> list[str]:
    sel = _select(db, employee_id, dfrom, dto)
    out = []
    for e in sel:
        plus = "+1" if _to_minutes(e["end"]) <= _to_minutes(e["start"]) else ""
        hours = store.fmt_hours(store.round_minutes(_raw_minutes(e["date"], e["start"], e["end"])))
        out.append(f"#{e['id']}  {e['date']}  {e['start']}-{e['end']}{plus}  {e['project']}  {hours}")
    return out if out else ["No entries"]


def _row_reason(date_s, start_s, end_s, proj, emp, entries, projects):
    try:
        parse_date(date_s)
    except Exception:
        return "invalid date"
    try:
        parse_time(start_s)
        parse_time(end_s)
    except Exception:
        return "invalid time"
    try:
        raw = _raw_minutes(date_s, start_s, end_s)
    except ValidationError:
        return "zero duration"
    if projects[proj]["closed"]:
        return "project closed"
    if raw > 720:
        return "longer than 12 hours"
    eid = _overlap_id(_abs_range({"date": date_s, "start": start_s, "end": end_s}), emp, entries)
    if eid is not None:
        return f"overlaps entry #{eid}"
    return None


def import_csv(db: dict, path: str) -> list[str]:
    p = Path(path)
    if not p.exists():
        raise NotFoundError(f"file not found: {path}")
    lines = p.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != HEADER:
        raise ValidationError("bad header")
    entries = db.setdefault("entries", [])
    employees = db.setdefault("employees", {})
    projects = db.setdefault("projects", {})
    imported = skipped = 0
    for lineno, row in enumerate(csv.reader(lines[1:]), start=2):
        if not row or (len(row) == 1 and row[0].strip() == ""):
            continue
        if len(row) != 6:
            reason = "wrong number of fields"
        else:
            emp, proj, date_s, start_s, end_s, note = row
            if emp not in employees:
                reason = "unknown employee"
            elif proj not in projects:
                reason = "unknown project"
            else:
                reason = _row_reason(date_s, start_s, end_s, proj, emp, entries, projects)
        if reason is not None:
            print(f"line {lineno}: {reason}", file=sys.stderr)
            skipped += 1
            continue
        eid = store.next_id(db)
        entries.append({"id": eid, "employee": emp, "project": proj,
                        "date": date_s, "start": start_s, "end": end_s, "note": note})
        imported += 1
    unit = "entry" if imported == 1 else "entries"
    return [f"Imported {imported} {unit}, skipped {skipped}"]


def export_csv(db: dict, path: str, dfrom: str | None, dto: str | None) -> str:
    if dfrom is not None:
        parse_date(dfrom)
    if dto is not None:
        parse_date(dto)
    if dfrom and dto and dfrom > dto:
        raise ValidationError("invalid range")
    entries = db.setdefault("entries", [])
    sel = [e for e in entries
           if (not dfrom or e["date"] >= dfrom) and (not dto or e["date"] <= dto)]
    sel.sort(key=lambda e: (e["date"], _to_minutes(e["start"]), e["id"]))
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["id", "employee", "project", "date", "start", "end", "minutes"])
        for e in sel:
            raw = _raw_minutes(e["date"], e["start"], e["end"])
            w.writerow([e["id"], e["employee"], e["project"], e["date"], e["start"], e["end"],
                        store.round_minutes(raw)])
    unit = "entry" if len(sel) == 1 else "entries"
    return f"Exported {len(sel)} {unit}"
