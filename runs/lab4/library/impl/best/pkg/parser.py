"""parser：argparse 子命令与参数声明，不调用业务模块。"""
from __future__ import annotations

import argparse


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="library")

    def sub(parent, dest):
        return parent.add_subparsers(dest=dest, required=True)

    cmd = sub(p, "command")

    reader = cmd.add_parser("reader")
    r = sub(reader, "subcommand")
    sp = r.add_parser("add")
    sp.add_argument("reader_id")
    sp.add_argument("name")
    sp.add_argument("--type", choices=["student", "staff"], default="student")
    for name in ("show", "suspend", "activate"):
        r.add_parser(name).add_argument("reader_id")
    r.add_parser("list")

    book = cmd.add_parser("book")
    b = sub(book, "subcommand")
    sp = b.add_parser("add")
    sp.add_argument("book_id")
    sp.add_argument("title")
    sp.add_argument("--author", default=None)
    sp.add_argument("--copies", default="1")
    for name in ("add-copies", "remove-copies"):
        sp = b.add_parser(name)
        sp.add_argument("book_id")
        sp.add_argument("n")
    b.add_parser("show").add_argument("book_id")
    b.add_parser("list").add_argument("--available", action="store_true")
    b.add_parser("search").add_argument("keyword")

    for name in ("borrow", "return", "renew"):
        sp = cmd.add_parser(name)
        sp.add_argument("reader_id")
        sp.add_argument("book_id")
        sp.add_argument("--date", required=True)

    cmd.add_parser("loans").add_argument("reader_id")
    cmd.add_parser("overdue").add_argument("--date", required=True)

    for name in ("hold", "unhold"):
        sp = cmd.add_parser(name)
        sp.add_argument("reader_id")
        sp.add_argument("book_id")
    cmd.add_parser("holds").add_argument("book_id")
    cmd.add_parser("fines").add_argument("reader_id")
    sp = cmd.add_parser("pay")
    sp.add_argument("reader_id")
    sp.add_argument("amount")

    imp = cmd.add_parser("import")
    i = sub(imp, "subcommand")
    i.add_parser("readers").add_argument("path")
    i.add_parser("books").add_argument("path")
    exp = cmd.add_parser("export")
    e = sub(exp, "subcommand")
    e.add_parser("loans").add_argument("path")

    cmd.add_parser("stats")
    cmd.add_parser("top").add_argument("--limit", default="5")
    return p
