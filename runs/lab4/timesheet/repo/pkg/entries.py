"""entries：工时记录的增删查与 CSV 导入导出（FR-006 ~ FR-010）。"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

from . import store
from .store import (ValidationError, NotFoundError, RuleError,
                    check_employee_id, check_project_code,
                    parse_date, parse_time, round_duration, fmt_duration)

HEADER = ["employee", "project", "date", "start", "end", "note"]


def _raw_duration(start: str, end: str) -> int:
    sh, sm = parse_time(start)
    eh, em = parse_time(end)
    d = (eh * 60 + em) - (sh * 60 + sm)
    return d + 1440 if d < 0 else d


def _find_overlap(entries: list, emp_id: str, date_str: str, start: str, end: str) -> int | None:
    d0 = parse_date(date_str).toordinal()
    sh, sm = parse_time(start)
    raw = _raw_duration(start, end)
    s, e = sh * 60 + sm, (sh * 60 + sm) + raw
    for en in entries:
        if en["employee"] != emp_id:
            continue
        r2 = _raw_duration(en["start"], en["end"])
        eh, em = parse_time(en["start"])
        t2 = eh * 60 + em
        d2 = parse_date(en["date"]).toordinal()
        if d2 == d0:
            a = t2
        elif d2 == d0 + 1:
            a = 1440 + t2
        elif d2 == d0 - 1:
            a = t2 - 1440
        else:
            continue
        b = a + r2
        if a < e and s < b:
            return en["id"]
    return None


def _row_reason(db: dict, emp: str, code: str, date_str: str, start: str, end: str) -> str | None:
    if emp not in db.setdefault("employees", {}):
        return "unknown employee"
    if code not in db.setdefault("projects", {}):
        return "unknown project"
    try:
        parse_date(date_str)
    except ValidationError:
        return "invalid date"
    try:
        parse_time(start)
        parse_time(end)
        raw = _raw_duration(start, end)
    except ValidationError:
        return "invalid time"
    if raw == 0:
        return "zero duration"
    if db["projects"][code]["closed"]:
        return "project closed"
    if raw > 12 * 60:
        return "entry longer than 12 hours"
    dup = _find_overlap(db.setdefault("entries", []), emp, date_str, start, end)
    if dup is not None:
        return f"overlaps entry #{dup}"
    return None


def _row_error(db: dict, emp: str, code: str, date_str: str, start: str, end: str) -> Exception | None:
    if emp not in db.setdefault("employees", {}):
        return ValidationError(f"unknown employee {emp}")
    if code not in db.setdefault("projects", {}):
        return ValidationError(f"unknown project {code}")
    try:
        parse_date(date_str)
        parse_time(start)
        parse_time(end)
        raw = _raw_duration(start, end)
    except ValidationError as exc:
        return exc
    if raw == 0:
        return ValidationError("zero duration")
    if db["projects"][code]["closed"]:
        return RuleError(f"project {code} is closed")
    if raw > 12 * 60:
        return RuleError("entry longer than 12 hours")
    dup = _find_overlap(db.setdefault("entries", []), emp, date_str, start, end)
    if dup is not None:
        return RuleError(f"overlaps entry #{dup}")
    return None


def _validate(db: dict, emp: str, code: str, date_str: str, start: str, end: str) -> int:
    check_employee_id(emp)
    check_project_code(code)
    parse_date(date_str)
    parse_time(start)
    parse_time(end)
    raw = _raw_duration(start, end)
    if raw == 0:
        raise ValidationError("zero duration")
    if emp not in db.setdefault("employees", {}):
        raise NotFoundError(f"employee {emp} not found")
    if code not in db.setdefault("projects", {}):
        raise NotFoundError(f"project {code} not found")
    if db["projects"][code]["closed"]:
        raise RuleError(f"project {code} is closed")
    if raw > 12 * 60:
        raise RuleError("entry longer than 12 hours")
    dup = _find_overlap(db.setdefault("entries", []), emp, date_str, start, end)
    if dup is not None:
        raise RuleError(f"overlaps entry #{dup}")
    return raw


def _in_range(date_str: str, fdate, tdate) -> bool:
    d = parse_date(date_str)
    return (fdate is None or d >= fdate) and (tdate is None or d <= tdate)


def _check_range(from_date: str | None, to_date: str | None):
    fdate = parse_date(from_date) if from_date else None
    tdate = parse_date(to_date) if to_date else None
    if fdate is not None and tdate is not None and fdate > tdate:
        raise ValidationError("invalid range")
    return fdate, tdate


def _entry_line(en: dict) -> str:
    end = en["end"]
    if parse_time(en["end"]) < parse_time(en["start"]):
        end += "+1"
    raw = _raw_duration(en["start"], en["end"])
    return (f"#{en['id']}  {en['date']}  {en['start']}-{end}  "
            f"{en['project']}  {fmt_duration(round_duration(raw))}")


def log_entry(db: dict, emp_id: str, code: str, date: str, start: str, end: str, note: str | None) -> str:
    raw = _validate(db, emp_id, code, date, start, end)
    entries = db.setdefault("entries", [])
    en_id = db.setdefault("next_id", 1)
    db["next_id"] = en_id + 1
    entries.append({"id": en_id, "employee": emp_id, "project": code,
                    "date": date, "start": start, "end": end, "note": note or ""})
    return f"Logged #{en_id} ({fmt_duration(round_duration(raw))})"


def delete_entry(db: dict, entry_id: str) -> None:
    if not entry_id.isdigit() or int(entry_id) <= 0:
        raise ValidationError(f"invalid entry {entry_id}")
    target = int(entry_id)
    entries = db.setdefault("entries", [])
    for en in entries:
        if en["id"] == target:
            entries.remove(en)
            return
    raise NotFoundError(f"entry {target} not found")


def list_entries(db: dict, emp_id: str, from_date: str | None, to_date: str | None) -> list[str]:
    db.setdefault("employees", {})
    db.setdefault("projects", {})
    if emp_id not in db["employees"]:
        raise NotFoundError(f"employee {emp_id} not found")
    fdate, tdate = _check_range(from_date, to_date)
    en_list = [en for en in db.setdefault("entries", [])
               if en["employee"] == emp_id and _in_range(en["date"], fdate, tdate)]
    en_list.sort(key=lambda en: (parse_date(en["date"]), parse_time(en["start"]), en["id"]))
    lines = [_entry_line(en) for en in en_list]
    return lines if lines else ["No entries"]


def import_entries(db: dict, path: str) -> str:
    p = Path(path)
    if not p.exists():
        raise NotFoundError(f"file not found: {path}")
    text = p.read_text(encoding="utf-8")
    rows = list(csv.reader(text.splitlines()))
    if not rows or rows[0] != HEADER:
        raise ValidationError("bad header")
    entries = db.setdefault("entries", [])
    imported = skipped = 0
    for lineno, row in enumerate(rows[1:], start=2):
        if not any(field.strip() for field in row):
            continue
        if len(row) != len(HEADER):
            reason = "wrong number of fields"
        else:
            emp, code, date_str, start, end, note = row
            reason = _row_reason(db, emp, code, date_str, start, end)
            if reason is None:
                en_id = db.setdefault("next_id", 1)
                db["next_id"] = en_id + 1
                entries.append({"id": en_id, "employee": emp, "project": code,
                                "date": date_str, "start": start, "end": end, "note": note})
                imported += 1
                continue
        skipped += 1
        print(f"line {lineno}: {reason}", file=sys.stderr)
    plural = "entry" if imported == 1 else "entries"
    return f"Imported {imported} {plural}, skipped {skipped}"


def export_entries(db: dict, path: str, from_date: str | None, to_date: str | None) -> None:
    fdate, tdate = _check_range(from_date, to_date)
    en_list = [en for en in db.setdefault("entries", [])
               if _in_range(en["date"], fdate, tdate)]
    en_list.sort(key=lambda en: (parse_date(en["date"]), parse_time(en["start"]), en["id"]))
    with Path(path).open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "employee", "project", "date", "start", "end", "minutes"])
        for en in en_list:
            writer.writerow([en["id"], en["employee"], en["project"], en["date"],
                             en["start"], en["end"],
                             round_duration(_raw_duration(en["start"], en["end"]))])
    plural = "entry" if len(en_list) == 1 else "entries"
    return f"Exported {len(en_list)} {plural}"
