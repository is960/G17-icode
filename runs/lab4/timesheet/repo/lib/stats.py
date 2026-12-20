"""stats：周工时、工资、项目报表与区间汇总（FR-011~FR-015）。"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from . import store
from .errors import NotFoundError, ValidationError, check_id, check_project_code, parse_date

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
CENT = Decimal("0.01")
HUNDRED = Decimal("100")


def _tmin(value: str) -> int:
    h, m = value.split(":")
    return int(h) * 60 + int(m)


def _duration(e: dict) -> int:
    s, t = _tmin(e["start"]), _tmin(e["end"])
    return store.round_minutes((t - s) % 1440)


def _week_days(d: date) -> list[date]:
    monday = d - timedelta(days=d.weekday())
    return [monday + timedelta(days=i) for i in range(7)]


def _employee(db: dict, employee_id: str) -> dict:
    emp = db.get("employees", {}).get(employee_id)
    if emp is None:
        raise NotFoundError(f"employee {employee_id} not found")
    return emp


def _overtime(day_minutes: list[int]) -> tuple[int, int]:
    weekday = sum(day_minutes[:5])
    weekend = sum(day_minutes[5:])
    overtime = weekend + max(0, weekday - 2400)
    return weekday + weekend - overtime, overtime


def _day_minutes(db: dict, employee_id: str, days: list[date]) -> list[int]:
    mins = [0] * 7
    for e in db.get("entries", []):
        if e["employee"] != employee_id:
            continue
        try:
            i = days.index(date.fromisoformat(e["date"]))
        except ValueError:
            continue
        mins[i] += _duration(e)
    return mins


def week_report(db: dict, employee_id: str, date_s: str) -> list[str]:
    employee_id = check_id(employee_id)
    d = parse_date(date_s)
    _employee(db, employee_id)
    days = _week_days(d)
    mins = _day_minutes(db, employee_id, days)
    total = sum(mins)
    _, overtime = _overtime(mins)
    lines = [f"{name}  {day.isoformat()}  {store.fmt_hours(m)}" for name, day, m in zip(WEEKDAYS, days, mins)]
    lines.append(f"Total  {store.fmt_hours(total)}")
    lines.append(f"Overtime  {store.fmt_hours(overtime)}")
    return lines


def pay_report(db: dict, employee_id: str, date_s: str) -> list[str]:
    employee_id = check_id(employee_id)
    d = parse_date(date_s)
    emp = _employee(db, employee_id)
    mins = _day_minutes(db, employee_id, _week_days(d))
    regular, overtime = _overtime(mins)
    rate = Decimal(emp["rate"])
    reg_pay = (Decimal(regular) / 60 * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    ot_pay = (Decimal(overtime) / 60 * rate * Decimal("1.5")).quantize(CENT, rounding=ROUND_HALF_UP)
    return [
        f"Regular  {store.fmt_hours(regular)}  {reg_pay}",
        f"Overtime  {store.fmt_hours(overtime)}  {ot_pay}",
        f"Total  {reg_pay + ot_pay}",
    ]


def project_report(db: dict, code: str) -> list[str]:
    code = check_project_code(code)
    project = db.get("projects", {}).get(code)
    if project is None:
        raise NotFoundError(f"project {code} not found")
    per: dict[str, int] = {}
    for e in db.get("entries", []):
        if e["project"] == code:
            per[e["employee"]] = per.get(e["employee"], 0) + _duration(e)
    if not per:
        return ["No entries"]
    total = sum(per.values())
    lines = [
        f"{emp_id}  {db['employees'][emp_id]['name']}  {store.fmt_hours(m)}"
        for emp_id, m in sorted(per.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    lines.append(f"Total  {store.fmt_hours(total)}")
    budget = project.get("budget")
    if budget is not None:
        pct = (Decimal(total) / 60 / budget * HUNDRED).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        suffix = "  OVER" if pct > 100 else ""
        lines.append(f"Budget  {store.fmt_hours(budget * 60)}  used {pct}%{suffix}")
    return lines


def summary(db: dict, dfrom: str, dto: str) -> list[str]:
    d1, d2 = parse_date(dfrom), parse_date(dto)
    if d1 > d2:
        raise ValidationError("invalid range")
    per: dict[str, int] = {}
    for e in db.get("entries", []):
        if dfrom <= e["date"] <= dto:
            per[e["project"]] = per.get(e["project"], 0) + _duration(e)
    per = {k: v for k, v in per.items() if v > 0}
    if not per:
        return ["No entries"]
    total = sum(per.values())
    lines = [f"{code}  {store.fmt_hours(m)}" for code, m in sorted(per.items())]
    lines.append(f"Total  {store.fmt_hours(total)}")
    return lines
