"""parser: 声明子命令、位置参数与选项（argparse），不调用业务模块。"""
from __future__ import annotations

import argparse


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="library")
    command = p.add_subparsers(dest="command", required=True)

    def sub(subs: argparse._SubParsersAction, name: str) -> argparse.ArgumentParser:
        return subs.add_parser(name)

    def subsub(par: argparse.ArgumentParser) -> argparse._SubParsersAction:
        return par.add_subparsers(dest="subcommand", required=True)

    # reader
    reader = sub(command, "reader")
    rsub = subsub(reader)
    a = sub(rsub, "add")
    a.add_argument("id")
    a.add_argument("name")
    a.add_argument("--type", choices=["student", "staff"], default="student")
    for name in ("show", "suspend", "activate"):
        sub(rsub, name).add_argument("id")
    sub(rsub, "list")

    # book
    book = sub(command, "book")
    bsub = subsub(book)
    a = sub(bsub, "add")
    a.add_argument("id")
    a.add_argument("title")
    a.add_argument("--author", default=None)
    a.add_argument("--copies", default="1")
    a = sub(bsub, "add-copies")
    a.add_argument("id")
    a.add_argument("n")
    a = sub(bsub, "remove-copies")
    a.add_argument("id")
    a.add_argument("n")
    sub(bsub, "show").add_argument("id")
    sub(bsub, "list").add_argument("--available", action="store_true")
    sub(bsub, "search").add_argument("keyword")

    # lending
    for name in ("borrow", "return", "renew"):
        a = sub(command, name)
        a.add_argument("reader")
        a.add_argument("book")
        a.add_argument("--date", required=True)
    sub(command, "loans").add_argument("reader")
    sub(command, "overdue").add_argument("--date", required=True)

    # reservations
    for name in ("hold", "unhold"):
        a = sub(command, name)
        a.add_argument("reader")
        a.add_argument("book")
    sub(command, "holds").add_argument("book")

    # fines
    sub(command, "fines").add_argument("reader")
    a = sub(command, "pay")
    a.add_argument("reader")
    a.add_argument("amount")

    # import / export
    isub = subsub(sub(command, "import"))
    sub(isub, "readers").add_argument("file")
    sub(isub, "books").add_argument("file")
    esub = subsub(sub(command, "export"))
    sub(esub, "loans").add_argument("file")

    # stats / top
    sub(command, "stats")
    sub(command, "top").add_argument("--limit", default="5")

    return p
