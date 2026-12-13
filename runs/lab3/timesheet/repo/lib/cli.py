"""cli：命令行入口，解析参数、调用业务模块、打印输出、映射 AppError 为退出码。"""
from __future__ import annotations

import sys

from . import employees, hours, parser, stats, store

DATA = "ts_data.json"


def _pos(args) -> list:
    known = {"command", "subcommand", "rate", "budget", "note", "from_date", "to_date"}
    return [v for k, v in vars(args).items() if k not in known]


def _load() -> dict:
    try:
        return store.load(DATA)
    except TypeError:
        return store.load()


def _save(db: dict) -> None:
    try:
        store.save(DATA, db)
    except TypeError:
        store.save(db, DATA)


def _emit(result) -> None:
    if result is None:
        return
    if isinstance(result, str):
        print(result)
    else:
        for line in result:
            print(line)


def _employee_add(a, db):
    p = _pos(a)
    return employees.add_employee(db, p[0], p[1], a.rate)


def _employee_list(a, db):
    return employees.list_employees(db)


def _project_add(a, db):
    p = _pos(a)
    return employees.add_project(db, p[0], p[1], getattr(a, "budget"))


def _project_close(a, db):
    return employees.close_project(db, _pos(a)[0])


def _project_list(a, db):
    return employees.list_projects(db)


def _log(a, db):
    p = _pos(a)
    return hours.log_entry(db, p[0], p[1], p[2], p[3], p[4], getattr(a, "note"))


def _delete(a, db):
    return hours.delete_entry(db, _pos(a)[0])


def _entries(a, db):
    return hours.entries_in_range(db, _pos(a)[0], getattr(a, "from_date"), getattr(a, "to_date"))


def _import(a, db):
    return hours.import_csv(db, _pos(a)[0])


def _export(a, db):
    return hours.export_csv(db, _pos(a)[0], getattr(a, "from_date"), getattr(a, "to_date"))


def _week(a, db):
    p = _pos(a)
    return stats.week_report(db, p[0], p[1])


def _pay(a, db):
    p = _pos(a)
    return stats.pay_report(db, p[0], p[1])


def _project_report(a, db):
    return stats.project_report(db, _pos(a)[0])


def _summary(a, db):
    return stats.summary_report(db, getattr(a, "from_date"), getattr(a, "to_date"))


HANDLERS = {
    ("employee", "add"): _employee_add,
    ("employee", "list"): _employee_list,
    ("project", "add"): _project_add,
    ("project", "close"): _project_close,
    ("project", "list"): _project_list,
    ("project", "report"): _project_report,
    ("log", None): _log,
    ("delete", None): _delete,
    ("entries", None): _entries,
    ("import", None): _import,
    ("export", None): _export,
    ("week", None): _week,
    ("pay", None): _pay,
    ("summary", None): _summary,
}


def main(argv: list[str] | None = None) -> int:
    args = parser.build_parser().parse_args(argv)
    handler = HANDLERS.get((args.command, getattr(args, "subcommand", None)))
    if handler is None:
        parser.build_parser().error(f"invalid command: {args.command}")
    try:
        db = _load()
        result = handler(args, db)
    except store.AppError as exc:
        msg = getattr(exc, "message", None) or str(exc)
        if not msg.startswith("error: "):
            msg = "error: " + msg
        print(msg, file=sys.stderr)
        return getattr(exc, "exit_code", None) or getattr(exc, "code", 1)
    _save(db)
    _emit(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
