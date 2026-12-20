"""ts 命令行入口：解析参数、调用业务模块、打印输出行、映射退出码。"""
from __future__ import annotations

import inspect
import sys

from lib import employees, parser, records, stats, store
from lib.errors import TsError

_DATA = "ts_data.json"


def _load() -> dict:
    n = len(inspect.signature(store.load).parameters)
    try:
        db = store.load(_DATA) if n else store.load()
    except FileNotFoundError:
        db = {}
    return db or {}


def _save(db: dict) -> None:
    if len(inspect.signature(store.save).parameters) >= 2:
        store.save(db, _DATA)
    else:
        store.save(db)


def _employee_add(db, a):
    return employees.add_employee(db, a.employee_id, a.name, a.rate)


def _employee_list(db, a):
    return employees.list_employees(db)


def _project_add(db, a):
    return employees.add_project(db, a.code, a.name, a.budget)


def _project_close(db, a):
    return employees.close_project(db, a.code)


def _project_list(db, a):
    return employees.list_projects(db)


def _log(db, a):
    return records.add_entry(db, a.employee_id, a.project_code, a.date,
                             a.start, a.end, a.note)


def _delete(db, a):
    return records.delete_entry(db, a.entry_id)


def _entries(db, a):
    return records.list_entries(db, a.employee_id, a.dfrom, a.dto)


def _import(db, a):
    return records.import_csv(db, a.path)


def _export(db, a):
    return records.export_csv(db, a.path, a.dfrom, a.dto)


def _week(db, a):
    return stats.week_report(db, a.employee_id, a.date)


def _pay(db, a):
    return stats.pay_report(db, a.employee_id, a.date)


def _project_report(db, a):
    return stats.project_report(db, a.code)


def _summary(db, a):
    return stats.summary(db, a.dfrom, a.dto)


_HANDLERS = {
    ("employee", "add"): _employee_add,
    ("employee", "list"): _employee_list,
    ("project", "add"): _project_add,
    ("project", "close"): _project_close,
    ("project", "list"): _project_list,
    ("project", "report"): _project_report,
    ("log",): _log,
    ("delete",): _delete,
    ("entries",): _entries,
    ("import",): _import,
    ("export",): _export,
    ("week",): _week,
    ("pay",): _pay,
    ("summary",): _summary,
}

_MUTATING = {
    ("employee", "add"), ("project", "add"), ("project", "close"),
    ("log",), ("delete",), ("import",),
}


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser.build_parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    key = (args.command, args.subcommand) if args.subcommand is not None else (args.command,)
    try:
        db = _load()
        result = _HANDLERS[key](db, args)
    except TsError as e:
        print(f"error: {e}", file=sys.stderr)
        return e.exit_code
    for line in (result if isinstance(result, (list, tuple)) else [result]):
        print(line)
    if key in _MUTATING:
        _save(db)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
