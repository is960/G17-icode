"""cli：命令行入口，分发命令、打印输出、异常到退出码的映射。"""
from __future__ import annotations

import sys
from pathlib import Path

from . import entries, parser as _parser, staff, stats, store

DATA = Path("data.json")


def _val(args, *names, default=None):
    for n in names:
        if hasattr(args, n):
            v = getattr(args, n)
            if v is not None:
                return v
    return default


def _sub(args):
    for n in ("subcommand", "action", "sub"):
        v = getattr(args, n, None)
        if v is not None:
            return v
    return None


def _key(args):
    top = getattr(args, "command", None)
    sub = _sub(args)
    if sub is not None:
        for k in ((top, sub), f"{top}_{sub}"):
            if k in DISPATCH:
                return k
        return (top, sub)
    if top in DISPATCH:
        return top
    k = (top.partition("_")[0], top.partition("_")[2])
    return k if k in DISPATCH else top


def _h_employee_add(db, a):
    return [staff.add_employee(db, _val(a, "emp_id", "employee_id"), _val(a, "name"), _val(a, "rate"))]


def _h_employee_list(db, a):
    return staff.list_employees(db)


def _h_project_add(db, a):
    return [staff.add_project(db, _val(a, "code", "project_code"), _val(a, "name"), _val(a, "budget"))]


def _h_project_close(db, a):
    code = _val(a, "code", "project_code")
    staff.close_project(db, code)
    return [f"Project {code} closed"]


def _h_project_list(db, a):
    return staff.list_projects(db)


def _h_log(db, a):
    return [entries.log_entry(db, _val(a, "emp_id", "employee_id"), _val(a, "code", "project_code"),
                              _val(a, "date"), _val(a, "start"), _val(a, "end"), _val(a, "note"))]


def _h_delete(db, a):
    eid = _val(a, "entry_id", "id")
    entries.delete_entry(db, eid)
    return [f"Deleted #{int(eid)}"]


def _h_entries(db, a):
    return entries.list_entries(db, _val(a, "emp_id", "employee_id"),
                                _val(a, "from_date", "from"), _val(a, "to_date", "to"))


def _h_import(db, a):
    return [entries.import_entries(db, _val(a, "path", "file"))]


def _h_export(db, a):
    lo, hi = _val(a, "from_date", "from"), _val(a, "to_date", "to")
    return [entries.export_entries(db, _val(a, "path", "file"), lo, hi)]


def _h_week(db, a):
    return stats.weekly_report(db, _val(a, "emp_id", "employee_id"), _val(a, "date"))


def _h_pay(db, a):
    return stats.pay_report(db, _val(a, "emp_id", "employee_id"), _val(a, "date"))


def _h_project_report(db, a):
    return stats.project_report(db, _val(a, "code", "project_code"))


def _h_summary(db, a):
    return stats.summary_report(db, _val(a, "from_date", "from"), _val(a, "to_date", "to"))


DISPATCH = {
    ("employee", "add"): _h_employee_add,
    ("employee", "list"): _h_employee_list,
    ("project", "add"): _h_project_add,
    ("project", "close"): _h_project_close,
    ("project", "list"): _h_project_list,
    ("project", "report"): _h_project_report,
    "log": _h_log,
    "delete": _h_delete,
    "entries": _h_entries,
    "import": _h_import,
    "export": _h_export,
    "week": _h_week,
    "pay": _h_pay,
    "summary": _h_summary,
}

MODIFYING = {("employee", "add"), ("project", "add"), ("project", "close"), "log", "delete", "import"}


def main(argv: list[str] | None = None) -> int:
    p = _parser.build_parser()
    args = p.parse_args(argv)
    key = _key(args)
    if key not in DISPATCH:
        p.error(f"unknown command: {key}")
    try:
        db = store.load_db(DATA)
        lines = DISPATCH[key](db, args)
        if key in MODIFYING:
            store.save_db(db, DATA)
        if lines:
            sys.stdout.write("\n".join(lines) + "\n")
    except (store.ValidationError, store.NotFoundError, store.RuleError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return getattr(exc, "exit_code", None) or getattr(exc, "code", 1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
