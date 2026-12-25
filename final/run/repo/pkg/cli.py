"""cli：命令行入口，解析参数、分派业务模块、打印输出行并映射退出码。"""
from __future__ import annotations

import re
import sys
from datetime import date as _date_cls

from . import store, decks, scheduling, history
from . import parser as parser_mod
from .errors import MemoError, ValidationError

DATA = "data.json"
_DECK_RE = re.compile(r"^[a-z][a-z0-9-]{1,15}$")
_INT_RE = re.compile(r"^[0-9]+$")
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def _deck(v: str) -> str:
    if not _DECK_RE.match(v):
        raise ValidationError(f"invalid deck {v}")
    return v


def _text(v: str) -> str:
    if not v.strip():
        raise ValidationError("empty text")
    return v


def _date(v: str) -> str:
    if not _DATE_RE.match(v):
        raise ValidationError(f"invalid date {v}")
    y, m, d = (int(p) for p in v.split("-"))
    try:
        _date_cls(y, m, d)
    except ValueError:
        raise ValidationError(f"invalid date {v}")
    return v


def _card(v: str) -> int:
    if not _INT_RE.match(v) or int(v) <= 0:
        raise ValidationError(f"invalid card {v}")
    return int(v)


def _limit(v: str) -> int:
    if not _INT_RE.match(v) or not 0 <= int(v) <= 999:
        raise ValidationError(f"invalid limit {v}")
    return int(v)


def _days(v: str) -> int:
    if not _INT_RE.match(v) or not 0 <= int(v) <= 999:
        raise ValidationError(f"invalid days {v}")
    return int(v)


def _check_grade(v: str) -> str:
    if v not in ("again", "good", "easy"):
        raise ValidationError(f"invalid grade {v}")
    return v


def _deck_add(db, args):
    d = _deck(args.deck)
    decks.add_deck(db, d, _text(args.name), _limit(args.new), _limit(args.review))
    return [f"Deck {d} added"]


def _deck_list(db, args):
    return decks.list_decks(db)


def _deck_set(db, args):
    d = _deck(args.deck)
    decks.set_limits(db, d, _limit(args.new), _limit(args.review))
    return [f"Deck {d} updated"]


def _card_add(db, args):
    d = _deck(args.deck)
    back = args.back if args.back is not None else args.front
    return decks.add_card(db, d, _text(args.front), _text(back))


def _card_list(db, args):
    return decks.list_cards(db, _deck(args.deck))


def _review(db, args):
    return scheduling.review_queue(db, _deck(args.deck), _date(args.date))


def _grade(db, args):
    return scheduling.grade_card(db, _card(args.card_id), _check_grade(args.grade), _date(args.date))


def _card_suspend(db, args):
    c = _card(args.card_id)
    scheduling.suspend_card(db, c)
    return [f"Suspended #{c}"]


def _card_resume(db, args):
    c = _card(args.card_id)
    scheduling.resume_card(db, c, _date(args.date))
    return [f"Resumed #{c}"]


def _history(db, args):
    f = _date(getattr(args, "from")) if getattr(args, "from") else None
    t = _date(args.to) if args.to else None
    return history.review_history(db, _deck(args.deck), f, t)


def _due(db, args):
    return history.due_cards(db, _deck(args.deck), _date(args.date))


def _stats(db, args):
    return history.stats(db, _deck(args.deck), _date(getattr(args, "from")), _date(args.to))


def _forecast(db, args):
    d = _deck(args.deck)
    return history.forecast(db, d, _date(args.date), _days(args.days))


_HANDLERS = {
    ("deck", "add"): _deck_add,
    ("deck", "list"): _deck_list,
    ("deck", "set"): _deck_set,
    ("card", "add"): _card_add,
    ("card", "list"): _card_list,
    ("card", "suspend"): _card_suspend,
    ("card", "resume"): _card_resume,
    "review": _review,
    "grade": _grade,
    "history": _history,
    "due": _due,
    "stats": _stats,
    "forecast": _forecast,
}

_MODIFYING = {
    ("deck", "add"),
    ("deck", "set"),
    ("card", "add"),
    ("card", "suspend"),
    ("card", "resume"),
    "grade",
}


def main(argv: list[str] | None = None) -> int:
    args = parser_mod.build_parser().parse_args(argv)
    sub = getattr(args, "subcommand", None)
    key = (args.command, sub) if sub is not None else args.command
    db = store.load(DATA)
    try:
        lines = _HANDLERS[key](db, args)
        if key in _MODIFYING:
            store.save(db, DATA)
    except MemoError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return getattr(exc, "code", getattr(exc, "exit_code", 1))
    if lines is None:
        lines = []
    if isinstance(lines, str):
        lines = [lines]
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
