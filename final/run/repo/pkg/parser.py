"""parser：argparse 命令模板与选项声明，不做业务校验。"""
from __future__ import annotations

import argparse


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(2, f"error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="memo", description="memo: spaced repetition memo tool")
    top = parser.add_subparsers(dest="command", required=True)

    deck_p = top.add_parser("deck")
    deck_sub = deck_p.add_subparsers(dest="subcommand", required=True)
    p = deck_sub.add_parser("add")
    p.add_argument("deck")
    p.add_argument("name")
    p.add_argument("--new", required=True)
    p.add_argument("--review", required=True)
    deck_sub.add_parser("list")
    p = deck_sub.add_parser("set")
    p.add_argument("deck")
    p.add_argument("--new", required=True)
    p.add_argument("--review", required=True)

    card_p = top.add_parser("card")
    card_sub = card_p.add_subparsers(dest="subcommand", required=True)
    p = card_sub.add_parser("add")
    p.add_argument("deck")
    p.add_argument("front")
    p.add_argument("back", nargs="?")
    p = card_sub.add_parser("list")
    p.add_argument("deck")
    p = card_sub.add_parser("suspend")
    p.add_argument("card_id")
    p = card_sub.add_parser("resume")
    p.add_argument("card_id")
    p.add_argument("--date", required=True)

    p = top.add_parser("review")
    p.add_argument("deck")
    p.add_argument("--date", required=True)
    p = top.add_parser("grade")
    p.add_argument("card_id")
    p.add_argument("grade")
    p.add_argument("--date", required=True)
    p = top.add_parser("history")
    p.add_argument("deck")
    p.add_argument("--from", dest="from", default=None)
    p.add_argument("--to", dest="to", default=None)
    p = top.add_parser("due")
    p.add_argument("deck")
    p.add_argument("--date", required=True)
    p = top.add_parser("stats")
    p.add_argument("deck")
    p.add_argument("--from", dest="from", required=True)
    p.add_argument("--to", dest="to", required=True)
    p = top.add_parser("forecast")
    p.add_argument("deck")
    p.add_argument("--date", required=True)
    p.add_argument("--days", required=True)

    return parser
