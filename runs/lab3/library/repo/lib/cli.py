"""cli：命令行入口，解析参数、分派到业务模块、统一输出与异常映射。"""
from __future__ import annotations

import datetime
import re
import sys
from decimal import Decimal
from pathlib import Path

from . import (catalog, errors, fines, importexport, lending, parser,
               readers, reservations, statistics, store)

_AMOUNT_RE = re.compile(r"^\d+(\.\d{1,2})?$")
_ERROR_TYPES = (errors.UsageError, errors.NotFoundError, errors.BusinessError)


def _die_usage(message: str):
    raise errors.UsageError(message)


def _parse_date(raw: str):
    try:
        return datetime.datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        _die_usage(f"invalid date {raw}")


def _parse_amount(raw: str):
    if not _AMOUNT_RE.match(raw) or Decimal(raw) <= 0:
        _die_usage(f"invalid amount {raw}")
    return Decimal(raw)


def _parse_int(raw: str, name: str):
    try:
        return int(raw, 10)
    except ValueError:
        _die_usage(f"invalid {name} {raw}")


def _path(raw: str):
    return Path(raw)


_DATA = Path("data.json")


def _command(args) -> tuple:
    group = getattr(args, "command", None)
    sub = getattr(args, "subcommand", None)
    if sub is not None:
        return (group, sub)
    return (group,)


def _run(cmd: tuple, args, db: dict):
    if cmd == ("reader", "add"):
        return readers.add_reader(db, args.id, args.name, args.type)
    if cmd == ("reader", "show"):
        return readers.show_reader(db, args.id)
    if cmd == ("reader", "suspend"):
        return readers.set_status(db, args.id, "suspended")
    if cmd == ("reader", "activate"):
        return readers.set_status(db, args.id, "active")
    if cmd == ("reader", "list"):
        return readers.list_readers(db)
    if cmd == ("book", "add"):
        return catalog.add_book(db, args.id, args.title, args.author,
                                _parse_int(args.copies, "copies"))
    if cmd == ("book", "add-copies"):
        return catalog.add_copies(db, args.id, _parse_int(args.n, "copies"))
    if cmd == ("book", "remove-copies"):
        return catalog.remove_copies(db, args.id, _parse_int(args.n, "copies"))
    if cmd == ("book", "show"):
        return catalog.show_book(db, args.id)
    if cmd == ("book", "list"):
        return catalog.list_books(db, args.available)
    if cmd == ("book", "search"):
        return catalog.search_books(db, args.keyword)
    if cmd == ("borrow",):
        return lending.borrow(db, args.reader, args.book, _parse_date(args.date))
    if cmd == ("return",):
        return lending.return_book(db, args.reader, args.book, _parse_date(args.date))
    if cmd == ("renew",):
        return lending.renew(db, args.reader, args.book, _parse_date(args.date))
    if cmd == ("loans",):
        return lending.list_loans(db, args.reader)
    if cmd == ("overdue",):
        return lending.overdue(db, _parse_date(args.date))
    if cmd == ("hold",):
        return reservations.hold(db, args.reader, args.book)
    if cmd == ("unhold",):
        return reservations.unhold(db, args.reader, args.book)
    if cmd == ("holds",):
        return reservations.list_holds(db, args.book)
    if cmd == ("fines",):
        return fines.list_fines(db, args.reader)
    if cmd == ("pay",):
        return fines.pay(db, args.reader, _parse_amount(args.amount))
    if cmd == ("import", "readers"):
        return importexport.import_readers(db, _path(args.file))
    if cmd == ("import", "books"):
        return importexport.import_books(db, _path(args.file))
    if cmd == ("export", "loans"):
        return importexport.export_loans(db, _path(args.file))
    if cmd == ("stats",):
        return statistics.stats(db)
    if cmd == ("top",):
        return statistics.top(db, _parse_int(args.limit, "limit"))
    _die_usage("unknown command")


def _exit_code(exc: Exception) -> int:
    return getattr(exc, "exit_code", None) or getattr(exc, "code", 1)


def main(argv: list[str] | None = None) -> int:
    args = parser.build_parser().parse_args(argv)
    db = store.load(_DATA)
    cmd = _command(args)
    try:
        lines = _run(cmd, args, db)
    except SystemExit:
        raise
    except _ERROR_TYPES as exc:
        print(f"error: {exc}", file=sys.stderr)
        return _exit_code(exc)
    store.save(db, _DATA)
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
