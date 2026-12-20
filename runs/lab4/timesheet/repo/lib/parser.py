"""parser: argparse 子命令与参数声明。"""
from __future__ import annotations

import argparse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ts")
    command = parser.add_subparsers(dest="command", required=True)

    emp = command.add_parser("employee")
    emp_sub = emp.add_subparsers(dest="subcommand", required=True)

    p = emp_sub.add_parser("add")
    p.add_argument("employee_id")
    p.add_argument("name")
    p.add_argument("--rate", required=True)

    emp_sub.add_parser("list")

    proj = command.add_parser("project")
    proj_sub = proj.add_subparsers(dest="subcommand", required=True)

    p = proj_sub.add_parser("add")
    p.add_argument("code")
    p.add_argument("name")
    p.add_argument("--budget", default=None)

    p = proj_sub.add_parser("close")
    p.add_argument("code")

    proj_sub.add_parser("list")

    p = proj_sub.add_parser("report")
    p.add_argument("code")

    p = command.add_parser("log")
    p.add_argument("employee_id")
    p.add_argument("project_code")
    p.add_argument("date")
    p.add_argument("start")
    p.add_argument("end")
    p.add_argument("--note", default="")

    p = command.add_parser("delete")
    p.add_argument("entry_id")

    p = command.add_parser("entries")
    p.add_argument("employee_id")
    p.add_argument("--from", dest="dfrom", default=None)
    p.add_argument("--to", dest="dto", default=None)

    p = command.add_parser("import")
    p.add_argument("path")

    p = command.add_parser("export")
    p.add_argument("path")
    p.add_argument("--from", dest="dfrom", default=None)
    p.add_argument("--to", dest="dto", default=None)

    p = command.add_parser("week")
    p.add_argument("employee_id")
    p.add_argument("date")

    p = command.add_parser("pay")
    p.add_argument("employee_id")
    p.add_argument("date")

    p = command.add_parser("summary")
    p.add_argument("--from", dest="dfrom", required=True)
    p.add_argument("--to", dest="dto", required=True)

    return parser
