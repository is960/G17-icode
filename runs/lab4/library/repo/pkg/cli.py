"""cli：命令行入口，按命令调度业务模块，打印输出行，异常映射退出码。"""
from __future__ import annotations

import sys
from pathlib import Path

from . import (catalog, checkout, errors, fines, impexp, parser, readers,
               reservations, statistics, store)
from .errors import BusinessError, NotFoundError, UsageError

DB_PATH = Path("lib.json")


def _pick(args, *names, default=None):
    for name in names:
        if hasattr(args, name):
            return getattr(args, name)
    return default


def _rid(args) -> str:
    return store.parse_id(_pick(args, "id", "reader_id"))


def _bid(args) -> str:
    return store.parse_id(_pick(args, "id", "book_id"))


def _date(args) -> str:
    return _pick(args, "date")


def _copies(value) -> int:
    if isinstance(value, int):
        n = value
    else:
        try:
            n = int(value)
        except ValueError:
            raise UsageError(f"invalid copies {value}")
    if not 1 <= n <= 20:
        raise UsageError(f"invalid copies {value}")
    return n


def _limit(value) -> int:
    if isinstance(value, int):
        n = value
    else:
        try:
            n = int(value)
        except ValueError:
            raise UsageError(f"invalid limit {value}")
    if n <= 0:
        raise UsageError(f"invalid limit {value}")
    return n


def h_reader_add(db, a):
    return readers.add_reader(db, _rid(a), store.clean_text(_pick(a, "name"), "name"), _pick(a, "type"))


def h_reader_show(db, a):
    return readers.show_reader(db, _rid(a))


def h_reader_suspend(db, a):
    return readers.set_status(db, _rid(a), "suspended")


def h_reader_activate(db, a):
    return readers.set_status(db, _rid(a), "active")


def h_reader_list(db, a):
    return readers.list_readers(db)


def h_book_add(db, a):
    bid = _bid(a)
    title = store.clean_text(_pick(a, "title"), "title")
    author = _pick(a, "author")
    if author is not None:
        author = author.strip()
    return catalog.add_book(db, bid, title, author, _copies(_pick(a, "copies")))


def h_book_add_copies(db, a):
    return catalog.add_copies(db, _bid(a), _copies(_pick(a, "n", "count")))


def h_book_remove_copies(db, a):
    return catalog.remove_copies(db, _bid(a), _copies(_pick(a, "n", "count")))


def h_book_show(db, a):
    return catalog.show_book(db, _bid(a))


def h_book_list(db, a):
    return catalog.list_books(db, available_only=bool(_pick(a, "available", default=False)))


def h_book_search(db, a):
    keyword = (_pick(a, "keyword") or "").strip()
    if not keyword:
        raise UsageError("empty keyword")
    return catalog.search_books(db, keyword)


def h_borrow(db, a):
    store.parse_date(_date(a))
    return checkout.borrow(db, _rid(a), _bid(a), _date(a))


def h_return(db, a):
    store.parse_date(_date(a))
    return checkout.return_book(db, _rid(a), _bid(a), _date(a))


def h_renew(db, a):
    store.parse_date(_date(a))
    return checkout.renew(db, _rid(a), _bid(a), _date(a))


def h_loans(db, a):
    return checkout.list_loans(db, _rid(a))


def h_overdue(db, a):
    return checkout.list_overdue(db, _date(a))


def h_hold(db, a):
    return reservations.hold(db, _rid(a), _bid(a))


def h_unhold(db, a):
    return reservations.unhold(db, _rid(a), _bid(a))


def h_holds(db, a):
    return reservations.list_holds(db, _bid(a))


def h_fines(db, a):
    return fines.list_fines(db, _rid(a))


def h_pay(db, a):
    reader_id = _rid(a)
    store.parse_amount(_pick(a, "amount"))
    return fines.pay_fine(db, reader_id, _pick(a, "amount"))


def h_import_readers(db, a):
    return impexp.import_readers(db, _pick(a, "file", "path"))


def h_import_books(db, a):
    return impexp.import_books(db, _pick(a, "file", "path"))


def h_export_loans(db, a):
    return impexp.export_loans(db, _pick(a, "file", "path"))


def h_stats(db, a):
    return statistics.overall_stats(db)


def h_top(db, a):
    return statistics.top_books(db, _limit(_pick(a, "limit")))


HANDLERS = {
    ("reader", "add"): h_reader_add,
    ("reader", "show"): h_reader_show,
    ("reader", "suspend"): h_reader_suspend,
    ("reader", "activate"): h_reader_activate,
    ("reader", "list"): h_reader_list,
    ("book", "add"): h_book_add,
    ("book", "add-copies"): h_book_add_copies,
    ("book", "remove-copies"): h_book_remove_copies,
    ("book", "show"): h_book_show,
    ("book", "list"): h_book_list,
    ("book", "search"): h_book_search,
    ("borrow", None): h_borrow,
    ("return", None): h_return,
    ("renew", None): h_renew,
    ("loans", None): h_loans,
    ("overdue", None): h_overdue,
    ("hold", None): h_hold,
    ("unhold", None): h_unhold,
    ("holds", None): h_holds,
    ("fines", None): h_fines,
    ("pay", None): h_pay,
    ("import", "readers"): h_import_readers,
    ("import", "books"): h_import_books,
    ("export", "loans"): h_export_loans,
    ("stats", None): h_stats,
    ("top", None): h_top,
}


def main(argv: list[str] | None = None) -> int:
    parser_obj = parser.build_parser()
    args = parser_obj.parse_args(argv)
    handler = HANDLERS.get((getattr(args, "command", None), getattr(args, "subcommand", None)))
    if handler is None:
        parser_obj.error("unrecognized command")
    db = store.load(DB_PATH)
    try:
        lines = handler(db, args)
    except (UsageError, NotFoundError, BusinessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return errors.to_exit_code(exc)
    store.save(DB_PATH, db)
    if isinstance(lines, str):
        lines = [lines]
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
