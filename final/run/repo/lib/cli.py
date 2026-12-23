"""cli：命令行入口，解析参数、调用业务模块、打印输出并映射异常退出码。"""
from __future__ import annotations

import sys
from pathlib import Path

from . import decks, errors, history, parser, scheduling, store
from .errors import BusinessError, NotFoundError, ParamError

DB_PATH = Path("memo.json")


def _lines(result):
    if result is None:
        return []
    if isinstance(result, str):
        return [result]
    return list(result)


def _cmd_deck_add(args):
    deck = errors.validate(args.deck, "deck")
    name = errors.validate(args.name, "text")
    new_limit = int(errors.validate(args.new, "limit"))
    review_limit = int(errors.validate(args.review, "limit"))
    db = store.load(DB_PATH)
    decks.add_deck(db, deck, name, new_limit, review_limit)
    store.save(DB_PATH, db)
    return [f"Deck {deck} added"]


def _cmd_deck_list(args):
    return _lines(decks.list_decks(store.load(DB_PATH)))


def _cmd_deck_set(args):
    deck = errors.validate(args.deck, "deck")
    new_limit = int(errors.validate(args.new, "limit"))
    review_limit = int(errors.validate(args.review, "limit"))
    db = store.load(DB_PATH)
    decks.set_limits(db, deck, new_limit, review_limit)
    store.save(DB_PATH, db)
    return [f"Deck {deck} updated"]


def _cmd_card_add(args):
    deck = errors.validate(args.deck, "deck")
    front = errors.validate(args.front, "text")
    back = errors.validate(args.back, "text")
    db = store.load(DB_PATH)
    card_id = decks.add_card(db, deck, front, back)
    store.save(DB_PATH, db)
    return [f"Added card #{card_id}"]


def _cmd_card_list(args):
    deck = errors.validate(args.deck, "deck")
    return _lines(decks.list_cards(store.load(DB_PATH), deck))


def _cmd_review(args):
    deck = errors.validate(args.deck, "deck")
    date = errors.validate(args.date, "date")
    return _lines(scheduling.review_queue(store.load(DB_PATH), deck, date))


def _cmd_grade(args):
    card_id = int(errors.validate(args.card, "card"))
    grade = errors.validate(args.grade, "grade")
    date = errors.validate(args.date, "date")
    db = store.load(DB_PATH)
    result = scheduling.grade(db, card_id, grade, date)
    store.save(DB_PATH, db)
    return _lines(result)


def _cmd_card_suspend(args):
    card_id = int(errors.validate(args.card, "card"))
    db = store.load(DB_PATH)
    result = scheduling.suspend(db, card_id)
    store.save(DB_PATH, db)
    return _lines(result) or [f"Suspended #{card_id}"]


def _cmd_card_resume(args):
    card_id = int(errors.validate(args.card, "card"))
    date = errors.validate(args.date, "date")
    db = store.load(DB_PATH)
    result = scheduling.resume(db, card_id, date)
    store.save(DB_PATH, db)
    return _lines(result) or [f"Resumed #{card_id}"]


def _cmd_history(args):
    deck = errors.validate(args.deck, "deck")
    from_date = args.from_date
    to_date = args.to_date
    from_date = errors.validate(from_date, "date") if from_date is not None else None
    to_date = errors.validate(to_date, "date") if to_date is not None else None
    return _lines(history.history(store.load(DB_PATH), deck, from_date, to_date))


def _cmd_due(args):
    deck = errors.validate(args.deck, "deck")
    date = errors.validate(args.date, "date")
    return _lines(history.due(store.load(DB_PATH), deck, date))


def _cmd_stats(args):
    deck = errors.validate(args.deck, "deck")
    from_date = errors.validate(args.from_date, "date")
    to_date = errors.validate(args.to_date, "date")
    return _lines(history.stats(store.load(DB_PATH), deck, from_date, to_date))


def _cmd_forecast(args):
    deck = errors.validate(args.deck, "deck")
    date = errors.validate(args.date, "date")
    days = int(errors.validate(args.days, "days"))
    return _lines(history.forecast(store.load(DB_PATH), deck, date, days))


_HANDLERS = {
    ("deck", "add"): _cmd_deck_add,
    ("deck", "list"): _cmd_deck_list,
    ("deck", "set"): _cmd_deck_set,
    ("card", "add"): _cmd_card_add,
    ("card", "list"): _cmd_card_list,
    ("card", "suspend"): _cmd_card_suspend,
    ("card", "resume"): _cmd_card_resume,
    ("review", None): _cmd_review,
    ("grade", None): _cmd_grade,
    ("history", None): _cmd_history,
    ("due", None): _cmd_due,
    ("stats", None): _cmd_stats,
    ("forecast", None): _cmd_forecast,
}


def _exit_code(exc: Exception) -> int:
    code = getattr(exc, "exit_code", None)
    if code is None:
        code = getattr(exc, "code", None)
    if code is None:
        if isinstance(exc, ParamError):
            code = 2
        elif isinstance(exc, NotFoundError):
            code = 3
        else:
            code = 4
    return int(code)


def main(argv: list[str] | None = None) -> int:
    p = parser.build_parser()

    def _usage_error(message: str):
        print(f"error: {message}", file=sys.stderr)
        raise SystemExit(2)

    p.error = _usage_error
    args = p.parse_args(argv)

    handler = _HANDLERS.get((args.command, getattr(args, "subcommand", None)))
    if handler is None:
        print("error: unknown command", file=sys.stderr)
        return 2

    try:
        lines = handler(args)
    except (ParamError, NotFoundError, BusinessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return _exit_code(exc)

    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
