"""parser：argparse 子命令与参数声明，不调用业务模块。"""
from __future__ import annotations

import argparse


def _reader_sub(parsers):
    s = parsers.add_parser("add")
    s.add_argument("reader_id")
    s.add_argument("name")
    s.add_argument("--type", default="student", choices=("student", "staff"))
    for cmd in ("show", "suspend", "activate"):
        parsers.add_parser(cmd).add_argument("reader_id")
    parsers.add_parser("list")


def _book_sub(parsers):
    s = parsers.add_parser("add")
    s.add_argument("book_id")
    s.add_argument("title")
    s.add_argument("--author", default=None)
    s.add_argument("--copies", type=int, default=None)
    for cmd in ("add-copies", "remove-copies"):
        s = parsers.add_parser(cmd)
        s.add_argument("book_id")
        s.add_argument("n", type=int)
    parsers.add_parser("show").add_argument("book_id")
    parsers.add_parser("list").add_argument("--available", action="store_true")
    parsers.add_parser("search").add_argument("keyword")


def _due_sub(parsers, cmd):
    s = parsers.add_parser(cmd)
    s.add_argument("reader_id")
    s.add_argument("book_id")
    s.add_argument("--date", required=True)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lib.cli")
    cmds = p.add_subparsers(dest="command", required=True)

    r = cmds.add_parser("reader")
    _reader_sub(r.add_subparsers(dest="subcommand", required=True))
    b = cmds.add_parser("book")
    _book_sub(b.add_subparsers(dest="subcommand", required=True))

    _due_sub(cmds, "borrow")
    _due_sub(cmds, "return")
    _due_sub(cmds, "renew")
    cmds.add_parser("loans").add_argument("reader_id")
    cmds.add_parser("overdue").add_argument("--date", required=True)

    h = cmds.add_parser("hold")
    h.add_argument("reader_id")
    h.add_argument("book_id")
    u = cmds.add_parser("unhold")
    u.add_argument("reader_id")
    u.add_argument("book_id")
    cmds.add_parser("holds").add_argument("book_id")

    cmds.add_parser("fines").add_argument("reader_id")
    s = cmds.add_parser("pay")
    s.add_argument("reader_id")
    s.add_argument("amount")

    imp = cmds.add_parser("import")
    subs = imp.add_subparsers(dest="subcommand", required=True)
    subs.add_parser("readers").add_argument("file")
    subs.add_parser("books").add_argument("file")
    exp = cmds.add_parser("export")
    exp.add_subparsers(dest="subcommand", required=True).add_parser("loans").add_argument("file")

    cmds.add_parser("stats")
    cmds.add_parser("top").add_argument("--limit", type=int, default=None)
    return p
