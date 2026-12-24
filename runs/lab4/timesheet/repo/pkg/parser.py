"""parser：argparse 子命令与参数声明。"""
from __future__ import annotations

import argparse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ts")
    commands = parser.add_subparsers(dest="command", required=True)

    employee = commands.add_parser("employee")
    emp_subs = employee.add_subparsers(dest="subcommand", required=True)

    p = emp_subs.add_parser("add")
    p.add_argument("emp_id")
    p.add_argument("name")
    p.add_argument("--rate", required=True)

    emp_subs.add_parser("list")

    project = commands.add_parser("project")
    proj_subs = project.add_subparsers(dest="subcommand", required=True)

    p = proj_subs.add_parser("add")
    p.add_argument("code")
    p.add_argument("name")
    p.add_argument("--budget", default=None)

    p = proj_subs.add_parser("close")
    p.add_argument("code")

    proj_subs.add_parser("list")

    p = proj_subs.add_parser("report")
    p.add_argument("code")

    p = commands.add_parser("log")
    p.add_argument("emp_id")
    p.add_argument("code")
    p.add_argument("date")
    p.add_argument("start")
    p.add_argument("end")
    p.add_argument("--note", default=None)

    p = commands.add_parser("delete")
    p.add_argument("entry_id")

    p = commands.add_parser("entries")
    p.add_argument("emp_id")
    p.add_argument("--from", dest="from_date", default=None)
    p.add_argument("--to", dest="to_date", default=None)

    p = commands.add_parser("import")
    p.add_argument("path")

    p = commands.add_parser("export")
    p.add_argument("path")
    p.add_argument("--from", dest="from_date", default=None)
    p.add_argument("--to", dest="to_date", default=None)

    p = commands.add_parser("week")
    p.add_argument("emp_id")
    p.add_argument("date")

    p = commands.add_parser("pay")
    p.add_argument("emp_id")
    p.add_argument("date")

    p = commands.add_parser("summary")
    p.add_argument("--from", dest="from_date", required=True)
    p.add_argument("--to", dest="to_date", required=True)

    return parser
