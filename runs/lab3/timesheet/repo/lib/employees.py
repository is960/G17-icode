"""employees：员工与项目的增、查、列、关（FR-001~FR-005）及存在性查询。"""
from __future__ import annotations

import re
from decimal import Decimal

from .store import AppError, format_duration

_ID_RE = re.compile(r"^E\d{3}$")
_CODE_RE = re.compile(r"^[A-Z]{3,6}$")
_RATE_RE = re.compile(r"^\d+(\.\d{1,2})?$")
_INT_RE = re.compile(r"^\d+$")


def _fail(message: str, exit_code: int) -> None:
    raise AppError(message, exit_code)


def _check_id(employee_id: str) -> None:
    if not _ID_RE.match(employee_id):
        _fail(f"invalid id {employee_id}", 2)


def _check_code(code: str) -> None:
    if not _CODE_RE.match(code):
        _fail(f"invalid project code {code}", 2)


def _clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        _fail("empty name", 2)
    return name


def add_employee(db: dict, employee_id: str, name: str, rate: str) -> str:
    _check_id(employee_id)
    name = _clean_name(name)
    if not _RATE_RE.match(rate) or Decimal(rate) <= 0:
        _fail(f"invalid rate {rate}", 2)
    employees = db.setdefault("employees", {})
    if employee_id in employees:
        _fail(f"employee {employee_id} already exists", 4)
    employees[employee_id] = {"name": name, "rate": rate}
    return f"Employee {employee_id} added"


def list_employees(db: dict) -> list[str]:
    employees = db.get("employees", {})
    if not employees:
        return ["No employees"]
    lines = []
    for eid in sorted(employees):
        e = employees[eid]
        rate = Decimal(e["rate"]).quantize(Decimal("0.01"))
        lines.append(f"{eid}  {e['name']}  {rate}")
    return lines


def add_project(db: dict, code: str, name: str, budget: str | None) -> str:
    _check_code(code)
    name = _clean_name(name)
    hours = None
    if budget is not None:
        if not _INT_RE.match(budget) or int(budget) <= 0:
            _fail(f"invalid budget {budget}", 2)
        hours = int(budget)
    projects = db.setdefault("projects", {})
    if code in projects:
        _fail(f"project {code} already exists", 4)
    projects[code] = {"name": name, "status": "open", "budget": hours}
    return f"Project {code} added"


def close_project(db: dict, code: str) -> str:
    _check_code(code)
    project = get_project(db, code)
    if project["status"] == "closed":
        _fail(f"project {code} already closed", 4)
    project["status"] = "closed"
    return f"Project {code} closed"


def list_projects(db: dict) -> list[str]:
    projects = db.get("projects", {})
    if not projects:
        return ["No projects"]
    entries = db.get("entries", [])
    lines = []
    for code in sorted(projects):
        p = projects[code]
        total = sum(e["minutes"] for e in entries if e["project"] == code)
        lines.append(f"{code}  {p['name']}  {p['status']}  {format_duration(total)}")
    return lines


def get_employee(db: dict, employee_id: str) -> dict:
    employees = db.get("employees", {})
    if employee_id not in employees:
        _fail(f"employee {employee_id} not found", 3)
    return employees[employee_id]


def get_project(db: dict, code: str) -> dict:
    projects = db.get("projects", {})
    if code not in projects:
        _fail(f"project {code} not found", 3)
    return projects[code]
