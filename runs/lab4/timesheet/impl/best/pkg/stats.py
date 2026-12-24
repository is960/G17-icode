"""stats：周工时、工资、项目与范围统计（FR-011 ~ FR-015）。"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from . import store

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
WORK_WEEK_LIMIT = 2400  # 40:00


def _entry_minutes(entry: dict) -> int:
    sh, sm = store.parse_time(entry["start"])
    end = entry["end"]
    overnight = end.endswith("+1")
    if overnight:
        end = end[:-2]
    eh, em = store.parse_time(end)
    minutes = (eh * 60 + em) - (sh * 60 + sm)
    if minutes < 0:
        minutes += 1440
    return store.round_duration(minutes)


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _daily_minutes(db: dict, emp_id: str, start: date) -> dict[date, int]:
    daily: dict[date, int] = {}
    for e in db.setdefault("entries", []):
        if e["employee"] != emp_id:
            continue
        d = date.fromisoformat(e["date"])
        if start <= d <= start + timedelta(days=6):
            daily[d] = daily.get(d, 0) + _entry_minutes(e)
    return daily


def _split_overtime(daily: dict[date, int]) -> tuple[int, int]:
    weekday = sum(v for d, v in daily.items() if d.weekday() < 5)
    weekend = sum(v for d, v in daily.items() if d.weekday() >= 5)
    overtime = weekend + max(0, weekday - WORK_WEEK_LIMIT)
    return sum(daily.values()) - overtime, overtime


def _check_employee(db: dict, emp_id: str, date: str) -> None:
    store.check_employee_id(emp_id)
    store.parse_date(date)
    if emp_id not in db.setdefault("employees", {}):
        raise store.NotFoundError(f"employee {emp_id} not found")


def weekly_report(db: dict, emp_id: str, date: str) -> list[str]:
    _check_employee(db, emp_id, date)
    daily = _daily_minutes(db, emp_id, _week_start(store.parse_date(date)))
    total = 0
    lines = []
    for i, name in enumerate(WEEKDAYS):
        cur = _week_start(store.parse_date(date)) + timedelta(days=i)
        total += daily.get(cur, 0)
        lines.append(f"{name}  {cur}  {store.fmt_duration(daily.get(cur, 0))}")
    _, overtime = _split_overtime(daily)
    lines.append(f"Total  {store.fmt_duration(total)}")
    lines.append(f"Overtime  {store.fmt_duration(overtime)}")
    return lines


def pay_report(db: dict, emp_id: str, date: str) -> list[str]:
    _check_employee(db, emp_id, date)
    daily = _daily_minutes(db, emp_id, _week_start(store.parse_date(date)))
    regular, overtime = _split_overtime(daily)
    rate = Decimal(db["employees"][emp_id]["rate"])
    reg_pay = (Decimal(regular) / 60 * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    ovt_pay = (Decimal(overtime) / 60 * rate * Decimal("1.5")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return [
        f"Regular  {store.fmt_duration(regular)}  {reg_pay:.2f}",
        f"Overtime  {store.fmt_duration(overtime)}  {ovt_pay:.2f}",
        f"Total  {reg_pay + ovt_pay:.2f}",
    ]


def project_report(db: dict, code: str) -> list[str]:
    store.check_project_code(code)
    projects = db.setdefault("projects", {})
    if code not in projects:
        raise store.NotFoundError(f"project {code} not found")
    per_emp: dict[str, int] = {}
    for e in db.setdefault("entries", []):
        if e["project"] == code:
            per_emp[e["employee"]] = per_emp.get(e["employee"], 0) + _entry_minutes(e)
    if not per_emp:
        return ["No entries"]
    employees = db.setdefault("employees", {})
    lines = []
    for emp_id, mins in sorted(per_emp.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"{emp_id}  {employees[emp_id]['name']}  {store.fmt_duration(mins)}")
    total = sum(per_emp.values())
    lines.append(f"Total  {store.fmt_duration(total)}")
    budget = projects[code].get("budget")
    if budget is not None:
        pct = (Decimal(total) / 60 / budget * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        line = f"Budget  {store.fmt_duration(budget * 60)}  used {pct:.1f}%"
        if pct > Decimal("100"):
            line += "  OVER"
        lines.append(line)
    return lines


def summary_report(db: dict, from_date: str, to_date: str) -> list[str]:
    start = store.parse_date(from_date)
    end = store.parse_date(to_date)
    if start > end:
        raise store.ValidationError("invalid range")
    per_proj: dict[str, int] = {}
    for e in db.setdefault("entries", []):
        mins = _entry_minutes(e)
        if mins <= 0:
            continue
        d = date.fromisoformat(e["date"])
        if start <= d <= end:
            per_proj[e["project"]] = per_proj.get(e["project"], 0) + mins
    if not per_proj:
        return ["No entries"]
    lines = [f"{code}  {store.fmt_duration(per_proj[code])}" for code in sorted(per_proj)]
    lines.append(f"Total  {store.fmt_duration(sum(per_proj.values()))}")
    return lines
