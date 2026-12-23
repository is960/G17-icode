"""parser：argparse 子命令与参数声明，不调用业务模块。"""
from __future__ import annotations

import argparse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="memo")
    sub = parser.add_subparsers(dest="command")

    deck = sub.add_parser("deck")
    deck_sub = deck.add_subparsers(dest="subcommand")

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

    card = sub.add_parser("card")
    card_sub = card.add_subparsers(dest="subcommand")

    p = card_sub.add_parser("add")
    p.add_argument("deck")
    p.add_argument("front")
    p.add_argument("back")

    p = card_sub.add_parser("list")
    p.add_argument("deck")

    p = card_sub.add_parser("suspend")
    p.add_argument("card")

    p = card_sub.add_parser("resume")
    p.add_argument("card")
    p.add_argument("--date", required=True)

    p = sub.add_parser("review")
    p.add_argument("deck")
    p.add_argument("--date", required=True)

    p = sub.add_parser("grade")
    p.add_argument("card")
    p.add_argument("grade")
    p.add_argument("--date", required=True)

    p = sub.add_parser("history")
    p.add_argument("deck")
    p.add_argument("--from", dest="from_date")
    p.add_argument("--to", dest="to_date")

    p = sub.add_parser("due")
    p.add_argument("deck")
    p.add_argument("--date", required=True)

    p = sub.add_parser("stats")
    p.add_argument("deck")
    p.add_argument("--from", dest="from_date", required=True)
    p.add_argument("--to", dest="to_date", required=True)

    p = sub.add_parser("forecast")
    p.add_argument("deck")
    p.add_argument("--date", required=True)
    p.add_argument("--days", required=True)

    return parser
