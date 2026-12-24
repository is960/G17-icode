"""员工与项目的增删查（FR-001 ~ FR-005）。"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from .store import (
    ValidationError,
    NotFoundError,
    RuleError,
    check_employee_id,
    check_project_code,
    parse_time,
    round_duration,
    fmt_duration,
)


def _check_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValidationError("empty name")
    return name


def _check_rate(rate: str) -> None:
    try:
        d = Decimal(rate)
    except InvalidOperation:
        raise ValidationError(f"invalid rate {rate}")
    if d <= 0 or d != d.quantize(Decimal("0.01")):
        raise ValidationError(f"invalid rate {rate}")


def _check_budget(budget: str) -> int:
    try:
        b = int(budget)
    except ValueError:
        raise ValidationError(f"invalid budget {budget}")
    if b <= 0:
        raise ValidationError(f"invalid budget {budget}")
    return b


def _entry_minutes(entry: dict) -> int:
    sh, sm = parse_time(entry["start"])
    eh, em = parse_time(entry["end"])
    m = eh * 60 + em - (sh * 60 + sm)
    if m < 0:
        m += 24 * 60
    return m


def add_employee(db: dict, emp_id: str, name: str, rate: str) -> str:
    check_employee_id(emp_id)
    name = _check_name(name)
    _check_rate(rate)
    employees = db.setdefault("employees", {})
    if emp_id in employees:
        raise RuleError(f"employee {emp_id} already exists")
    employees[emp_id] = {"name": name, "rate": rate}
    return f"Employee {emp_id} added"


def list_employees(db: dict) -> list[str]:
    employees = db.get("employees", {})
    if not employees:
        return ["No employees"]
    return [
        f"{eid}  {employees[eid]['name']}  {Decimal(employees[eid]['rate']):.2f}"
        for eid in sorted(employees)
    ]


def add_project(db: dict, code: str, name: str, budget: str | None) -> str:
    check_project_code(code)
    name = _check_name(name)
    hours = _check_budget(budget) if budget is not None else None
    projects = db.setdefault("projects", {})
    if code in projects:
        raise RuleError(f"project {code} already exists")
    projects[code] = {"name": name, "budget": hours, "closed": False}
    return f"Project {code} added"


def close_project(db: dict, code: str) -> None:
    projects = db.get("projects", {})
    if code not in projects:
        raise NotFoundError(f"project {code} not found")
    if projects[code]["closed"]:
        raise RuleError(f"project {code} already closed")
    projects[code]["closed"] = True


def list_projects(db: dict) -> list[str]:
    projects = db.get("projects", {})
    if not projects:
        return ["No projects"]
    lines = []
    for code in sorted(projects):
        p = projects[code]
        total = sum(
            round_duration(_entry_minutes(e))
            for e in db.get("entries", [])
            if e["project"] == code
        )
        status = "closed" if p["closed"] else "open"
        lines.append(f"{code}  {p['name']}  {status}  {fmt_duration(total)}")
    return lines
