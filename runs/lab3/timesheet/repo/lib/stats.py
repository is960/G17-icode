"""stats：周工时、加班拆分、工资、项目报表与汇总（FR-011~FR-015）。"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from lib import employees, store

EMP_RE = re.compile(r"^E\d{3}$")
CODE_RE = re.compile(r"^[A-Z]{3,6}$")
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _week_by_day(db: dict, employee_id: str, date: str) -> tuple[date, dict[int, int]]:
    if not EMP_RE.match(employee_id):
        raise store.AppError(f"invalid id {employee_id}", 2)
    parsed = store.parse_date(date).date()
    start = parsed - timedelta(days=parsed.weekday())
    employees.get_employee(db, employee_id)
    entries = db.get("entries", [])
    by_day = {}
    for i in range(7):
        iso = (start + timedelta(days=i)).isoformat()
        by_day[i] = sum(
            e["minutes"] for e in entries
            if e["employee"] == employee_id and e["date"] == iso
        )
    return start, by_day


def week_report(db: dict, employee_id: str, date: str) -> list[str]:
    start, by_day = _week_by_day(db, employee_id, date)
    lines = [
        f"{DAYS[i]}  {(start + timedelta(days=i)).isoformat()}  "
        f"{store.format_duration(by_day[i])}"
        for i in range(7)
    ]
    total = sum(by_day.values())
    _, overtime = split_overtime(by_day)
    lines.append(f"Total  {store.format_duration(total)}")
    lines.append(f"Overtime  {store.format_duration(overtime)}")
    return lines


def split_overtime(by_day: dict) -> tuple[int, int]:
    weekday = sum(by_day.get(i, 0) for i in range(5))
    weekend = sum(by_day.get(i, 0) for i in (5, 6))
    return min(weekday, 2400), weekend + max(0, weekday - 2400)


def pay_report(db: dict, employee_id: str, date: str) -> list[str]:
    _, by_day = _week_by_day(db, employee_id, date)
    emp = employees.get_employee(db, employee_id)
    regular, overtime = split_overtime(by_day)
    rate = Decimal(emp["rate"])
    reg_pay = (Decimal(regular) / 60 * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    ot_pay = (Decimal(overtime) / 60 * rate * Decimal("1.5")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return [
        f"Regular  {store.format_duration(regular)}  {reg_pay:.2f}",
        f"Overtime  {store.format_duration(overtime)}  {ot_pay:.2f}",
        f"Total  {reg_pay + ot_pay:.2f}",
    ]


def project_report(db: dict, code: str) -> list[str]:
    if not CODE_RE.match(code):
        raise store.AppError(f"invalid project code {code}", 2)
    project = employees.get_project(db, code)
    per: dict[str, int] = {}
    for e in db.get("entries", []):
        if e["project"] == code:
            per[e["employee"]] = per.get(e["employee"], 0) + e["minutes"]
    if not per:
        return ["No entries"]
    items = sorted(per.items(), key=lambda kv: (-kv[1], kv[0]))
    lines = [
        f"{eid}  {employees.get_employee(db, eid)['name']}  {store.format_duration(m)}"
        for eid, m in items
    ]
    total = sum(per.values())
    lines.append(f"Total  {store.format_duration(total)}")
    budget = project.get("budget")
    if budget:
        budget_min = budget * 60
        pct = (Decimal(total) / Decimal(budget_min) * 100).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        line = f"Budget  {store.format_duration(budget_min)}  used {pct}%"
        if pct > Decimal("100"):
            line += "  OVER"
        lines.append(line)
    return lines


def summary_report(db: dict, from_date: str | None, to_date: str | None) -> list[str]:
    if from_date is not None:
        store.parse_date(from_date)
    if to_date is not None:
        store.parse_date(to_date)
    if from_date is not None and to_date is not None and from_date > to_date:
        raise store.AppError("invalid range", 2)
    per: dict[str, int] = {}
    for e in db.get("entries", []):
        if from_date is not None and e["date"] < from_date:
            continue
        if to_date is not None and e["date"] > to_date:
            continue
        per[e["project"]] = per.get(e["project"], 0) + e["minutes"]
    items = sorted((c, m) for c, m in per.items() if m > 0)
    if not items:
        return ["No entries"]
    lines = [f"{code}  {store.format_duration(m)}" for code, m in items]
    lines.append(f"Total  {store.format_duration(sum(m for _, m in items))}")
    return lines
