"""parser：argparse 子命令与参数声明，不含业务逻辑。"""
from __future__ import annotations

import argparse


def _add_range(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--from", dest="from_date")
    sub.add_argument("--to", dest="to_date")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="timesheet")
    commands = parser.add_subparsers(dest="command", required=True)

    emp = commands.add_parser("employee")
    emp_subs = emp.add_subparsers(dest="subcommand", required=True)
    add = emp_subs.add_parser("add")
    add.add_argument("employee_id")
    add.add_argument("name")
    add.add_argument("--rate", required=True)
    emp_subs.add_parser("list")

    proj = commands.add_parser("project")
    proj_subs = proj.add_subparsers(dest="subcommand", required=True)
    pad = proj_subs.add_parser("add")
    pad.add_argument("code")
    pad.add_argument("name")
    pad.add_argument("--budget")
    pclos = proj_subs.add_parser("close")
    pclos.add_argument("code")
    proj_subs.add_parser("list")
    preport = proj_subs.add_parser("report")
    preport.add_argument("code")

    log = commands.add_parser("log")
    log.add_argument("employee_id")
    log.add_argument("code")
    log.add_argument("date")
    log.add_argument("start")
    log.add_argument("end")
    log.add_argument("--note")

    dele = commands.add_parser("delete")
    dele.add_argument("entry_id")

    ents = commands.add_parser("entries")
    ents.add_argument("employee_id")
    _add_range(ents)

    imp = commands.add_parser("import")
    imp.add_argument("path")

    exp = commands.add_parser("export")
    exp.add_argument("path")
    _add_range(exp)

    week = commands.add_parser("week")
    week.add_argument("employee_id")
    week.add_argument("date")

    pay = commands.add_parser("pay")
    pay.add_argument("employee_id")
    pay.add_argument("date")

    summ = commands.add_parser("summary")
    _add_range(summ)

    return parser
