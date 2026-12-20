"""cli：命令行入口，按命令调用业务模块并统一打印输出与错误。"""
from __future__ import annotations

import sys
from pathlib import Path

from . import (
    borrowing,
    catalog,
    fines,
    import_export,
    parser,
    readers,
    reservations,
    statistics,
    store,
)

DATA = Path("data.json")

MAX_COPIES = 20


class _ParamError(Exception):
    """参数错误（退出码 2），与 store.LibError 同样处理。"""

    code = 2

    def __init__(self, message: str) -> None:
        super().__init__(message)


def _rid(a):
    return store.parse_id(a.reader_id)


def _bid(a):
    return store.parse_id(a.book_id)


def _day(a):
    return store.parse_date(a.date)


def _copies(value: int | None) -> int:
    if value is None:
        value = 1
    if not 1 <= value <= MAX_COPIES:
        raise _ParamError(f"invalid copies {value}")
    return value


def _reader_add(a, db):
    return readers.add_reader(db, _rid(a), store.validate_text(a.name, "name"), a.type)


def _reader_show(a, db):
    return readers.show_reader(db, _rid(a))


def _reader_suspend(a, db):
    rid = _rid(a)
    readers.set_status(db, rid, "suspended")
    return [f"Reader {rid} suspended"]


def _reader_activate(a, db):
    rid = _rid(a)
    readers.set_status(db, rid, "active")
    return [f"Reader {rid} activated"]


def _reader_list(a, db):
    return readers.list_readers(db)


def _book_add(a, db):
    author = a.author
    if author is not None:
        author = store.validate_text(author, "author") if author.strip() else ""
    return catalog.add_book(
        db, _bid(a), store.validate_text(a.title, "title"), author or "", _copies(a.copies)
    )


def _book_add_copies(a, db):
    return catalog.add_copies(db, _bid(a), _copies(a.n))


def _book_remove_copies(a, db):
    return catalog.remove_copies(db, _bid(a), _copies(a.n))


def _book_show(a, db):
    return catalog.show_book(db, _bid(a))


def _book_list(a, db):
    return catalog.list_books(db, a.available)


def _book_search(a, db):
    keyword = a.keyword.strip()
    if not keyword:
        raise _ParamError("empty keyword")
    return catalog.search_books(db, keyword)


def _borrow(a, db):
    return borrowing.borrow(db, _rid(a), _bid(a), _day(a))


def _return(a, db):
    return borrowing.return_book(db, _rid(a), _bid(a), _day(a))


def _renew(a, db):
    return borrowing.renew_loan(db, _rid(a), _bid(a), _day(a))


def _loans(a, db):
    return borrowing.list_loans(db, _rid(a))


def _overdue(a, db):
    return borrowing.list_overdue(db, _day(a))


def _hold(a, db):
    return reservations.add_hold(db, _rid(a), _bid(a))


def _unhold(a, db):
    return reservations.cancel_hold(db, _rid(a), _bid(a))


def _holds(a, db):
    return reservations.list_holds(db, _bid(a))


def _fines(a, db):
    return fines.list_fines(db, _rid(a))


def _pay(a, db):
    return fines.pay_fine(db, _rid(a), store.parse_amount(a.amount))


def _import_readers(a, db):
    return import_export.import_readers(db, Path(a.file))


def _import_books(a, db):
    return import_export.import_books(db, Path(a.file))


def _export_loans(a, db):
    return import_export.export_loans(db, Path(a.file))


def _stats(a, db):
    return statistics.summary(db)


def _top(a, db):
    limit = a.limit
    if limit is not None and limit <= 0:
        raise _ParamError(f"invalid limit {limit}")
    return statistics.top_books(db, limit)


COMMANDS = {
    ("reader", "add"): (_reader_add, True),
    ("reader", "show"): (_reader_show, False),
    ("reader", "suspend"): (_reader_suspend, True),
    ("reader", "activate"): (_reader_activate, True),
    ("reader", "list"): (_reader_list, False),
    ("book", "add"): (_book_add, True),
    ("book", "add-copies"): (_book_add_copies, True),
    ("book", "remove-copies"): (_book_remove_copies, True),
    ("book", "show"): (_book_show, False),
    ("book", "list"): (_book_list, False),
    ("book", "search"): (_book_search, False),
    ("borrow", None): (_borrow, True),
    ("return", None): (_return, True),
    ("renew", None): (_renew, True),
    ("loans", None): (_loans, False),
    ("overdue", None): (_overdue, False),
    ("hold", None): (_hold, True),
    ("unhold", None): (_unhold, True),
    ("holds", None): (_holds, False),
    ("fines", None): (_fines, False),
    ("pay", None): (_pay, True),
    ("import", "readers"): (_import_readers, True),
    ("import", "books"): (_import_books, True),
    ("export", "loans"): (_export_loans, False),
    ("stats", None): (_stats, False),
    ("top", None): (_top, False),
}


def main(argv: list[str] | None = None) -> int:
    p = parser.build_parser()
    args = p.parse_args(argv)
    handler, save = COMMANDS.get((args.command, getattr(args, "subcommand", None)))
    if handler is None:
        p.error("invalid command")
    db = store.load(DATA)
    try:
        lines = handler(args, db)
    except (store.LibError, _ParamError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(getattr(exc, "code", 2))
    if save:
        store.save(DATA, db)
    for line in lines or ():
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
