"""employees：员工与项目的登记、列出、关闭（FR-001~FR-005）。"""
from __future__ import annotations

import re
from decimal import Decimal

from . import store
from .errors import BusinessError, NotFoundError, ValidationError, check_id, check_project_code

_RATE_RE = re.compile(r'^\d+(\.\d{1,2})?$')
_INT_RE = re.compile(r'^\d+$')


def _clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValidationError('empty name')
    return name


def _valid_rate(rate: str) -> bool:
    if not _RATE_RE.match(rate):
        return False
    return Decimal(rate) > 0


def add_employee(db: dict, employee_id: str, name: str, rate: str) -> str:
    eid = check_id(employee_id)
    clean = _clean_name(name)
    if not _valid_rate(rate):
        raise ValidationError(f'invalid rate {rate}')
    employees = db.setdefault('employees', {})
    if eid in employees:
        raise BusinessError(f'employee {eid} already exists')
    employees[eid] = {'name': clean, 'rate': rate}
    return f'Employee {eid} added'


def list_employees(db: dict) -> list[str]:
    employees = db.setdefault('employees', {})
    if not employees:
        return ['No employees']
    return [f'{eid}  {employees[eid]["name"]}  {Decimal(employees[eid]["rate"]).quantize(Decimal("0.01"))}'
            for eid in sorted(employees)]


def add_project(db: dict, code: str, name: str, budget: str | None) -> str:
    code = check_project_code(code)
    clean = _clean_name(name)
    b = None
    if budget is not None:
        if not _INT_RE.match(budget) or int(budget) <= 0:
            raise ValidationError(f'invalid budget {budget}')
        b = int(budget)
    projects = db.setdefault('projects', {})
    if code in projects:
        raise BusinessError(f'project {code} already exists')
    projects[code] = {'name': clean, 'budget': b, 'closed': False}
    return f'Project {code} added'


def close_project(db: dict, code: str) -> str:
    code = check_project_code(code)
    projects = db.setdefault('projects', {})
    if code not in projects:
        raise NotFoundError(f'project {code} not found')
    if projects[code]['closed']:
        raise BusinessError(f'project {code} already closed')
    projects[code]['closed'] = True
    return f'Project {code} closed'


def _entry_minutes(entry: dict) -> int:
    sh, sm = map(int, entry['start'].split(':'))
    eh, em = map(int, entry['end'].split(':'))
    minutes = (eh * 60 + em) - (sh * 60 + sm)
    if minutes <= 0:
        minutes += 24 * 60
    return store.round_minutes(minutes)


def list_projects(db: dict) -> list[str]:
    projects = db.setdefault('projects', {})
    if not projects:
        return ['No projects']
    totals: dict[str, int] = {}
    for entry in db.get('entries', []):
        totals[entry['project']] = totals.get(entry['project'], 0) + _entry_minutes(entry)
    lines = []
    for code in sorted(projects):
        p = projects[code]
        status = 'closed' if p['closed'] else 'open'
        lines.append(f'{code}  {p["name"]}  {status}  {store.fmt_hours(totals.get(code, 0))}')
    return lines
