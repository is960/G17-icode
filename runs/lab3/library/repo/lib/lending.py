"""lending：借书、还书、续借、借阅列表与逾期列表（FR-011~FR-015）。"""
from __future__ import annotations

import datetime
from decimal import Decimal, ROUND_HALF_UP

from . import catalog, readers
from .errors import BusinessError

RULES = {
    "student": {"limit": 3, "days": 14, "rate": Decimal("0.50")},
    "staff": {"limit": 10, "days": 28, "rate": Decimal("0.20")},
}
FINE_CAP = Decimal("20.00")
CENTS = Decimal("0.01")


def _loans(db):
    return db.setdefault("loans", [])


def _holds(db):
    return db.setdefault("holds", {})


def _fines(db):
    return db.setdefault("fines", {})


def _fmt_money(v: Decimal) -> str:
    return str(v.quantize(CENTS, rounding=ROUND_HALF_UP))


def _active_loan(db, reader_id: str, book_id: str):
    for ln in _loans(db):
        if ln["reader"] == reader_id and ln["book"] == book_id \
                and "returned" not in ln:
            return ln
    return None


def _active_loans(db, reader_id: str):
    return [ln for ln in _loans(db)
            if ln["reader"] == reader_id and "returned" not in ln]


def _fine(rule: dict, days: int) -> Decimal:
    return min((rule["rate"] * days).quantize(CENTS, rounding=ROUND_HALF_UP),
               FINE_CAP)


def _release_copies(db, book_id: str, count: int) -> list[str]:
    lines = []
    for _ in range(count):
        hold = next((h for h in _holds(db).get(book_id, [])
                     if h["state"] == "waiting"), None)
        if hold is None:
            break
        hold["state"] = "ready"
        lines.append(f"Held for {hold['reader']}")
    return lines


def borrow(db: dict, reader_id: str, book_id: str, on_date: date) -> list[str]:
    reader = readers.get_reader(db, reader_id)
    catalog.get_book(db, book_id)
    rule = RULES[reader["type"]]
    if reader["status"] == "suspended":
        raise BusinessError(f"reader {reader_id} is suspended")
    if any(ln["due"] < on_date.isoformat() for ln in _active_loans(db, reader_id)):
        raise BusinessError(f"reader {reader_id} has overdue loans")
    unpaid = Decimal("0")
    for f in _fines(db).get(reader_id, []):
        unpaid += f["amount"] - f["paid"]
    if unpaid > Decimal("10.00"):
        raise BusinessError(f"reader {reader_id} has unpaid fines over 10.00")
    if len(_active_loans(db, reader_id)) >= rule["limit"]:
        raise BusinessError("loan limit reached")
    if _active_loan(db, reader_id, book_id) is not None:
        raise BusinessError(f"reader {reader_id} already has {book_id}")
    reserved = next((h for h in _holds(db).get(book_id, [])
                     if h["state"] == "ready" and h["reader"] == reader_id), None)
    if reserved is None and catalog.available_copies(db, book_id) <= 0:
        raise BusinessError("no copies available")
    if reserved is not None:
        _holds(db)[book_id].remove(reserved)
    loan = {"reader": reader_id, "book": book_id,
            "borrowed": on_date.isoformat(),
            "due": (on_date + datetime.timedelta(days=rule["days"])).isoformat(),
            "renewals": 0}
    _loans(db).append(loan)
    return [f"Borrowed {book_id} by {reader_id}, due {loan['due']}"]


def return_book(db: dict, reader_id: str, book_id: str, on_date: date) -> list[str]:
    reader = readers.get_reader(db, reader_id)
    catalog.get_book(db, book_id)
    loan = _active_loan(db, reader_id, book_id)
    if loan is None:
        raise BusinessError(f"reader {reader_id} does not have {book_id}")
    if on_date.isoformat() < loan["borrowed"]:
        raise BusinessError("return date before borrow date")
    lines = [f"Returned {book_id} by {reader_id}"]
    if on_date.isoformat() > loan["due"]:
        days = (on_date - datetime.date.fromisoformat(loan["due"])).days
        amount = _fine(RULES[reader["type"]], days)
        _fines(db).setdefault(reader_id, []).append(
            {"date": on_date.isoformat(), "book": book_id,
             "amount": amount, "paid": Decimal("0")})
        plural = "day" if days == 1 else "days"
        lines.append(f"Overdue {days} {plural}, fine {_fmt_money(amount)}")
    loan["returned"] = on_date.isoformat()
    lines.extend(_release_copies(db, book_id, 1))
    return lines


def renew(db: dict, reader_id: str, book_id: str, on_date: date) -> list[str]:
    reader = readers.get_reader(db, reader_id)
    catalog.get_book(db, book_id)
    loan = _active_loan(db, reader_id, book_id)
    if loan is None:
        raise BusinessError(f"reader {reader_id} does not have {book_id}")
    if reader["status"] == "suspended":
        raise BusinessError(f"reader {reader_id} is suspended")
    if on_date.isoformat() > loan["due"]:
        raise BusinessError("loan is overdue")
    if loan["renewals"] >= 2:
        raise BusinessError("renewal limit reached")
    if _holds(db).get(book_id):
        raise BusinessError("book has pending holds")
    rule = RULES[reader["type"]]
    loan["due"] = (datetime.date.fromisoformat(loan["due"])
                   + datetime.timedelta(days=rule["days"])).isoformat()
    loan["renewals"] += 1
    return [f"Renewed {book_id} for {reader_id}, due {loan['due']}"]


def list_loans(db: dict, reader_id: str) -> list[str]:
    loans = _active_loans(db, reader_id)
    if not loans:
        return ["No loans"]
    loans = sorted(loans, key=lambda ln: (ln["due"], ln["book"]))
    return [f"{ln['book']}  {catalog.get_book(db, ln['book'])['title']}  "
            f"due {ln['due']}  renewed {ln['renewals']}" for ln in loans]


def overdue(db: dict, on_date: date) -> list[str]:
    rows = []
    for ln in _loans(db):
        if "returned" in ln or ln["due"] >= on_date.isoformat():
            continue
        reader = readers.get_reader(db, ln["reader"])
        days = (on_date - datetime.date.fromisoformat(ln["due"])).days
        rows.append((days, ln["reader"], ln["book"],
                     _fine(RULES[reader["type"]], days)))
    if not rows:
        return ["No overdue loans"]
    rows.sort(key=lambda r: (-r[0], r[1], r[2]))
    return [f"{reader}  {book}  {days} {'day' if days == 1 else 'days'}  "
            f"{_fmt_money(fine)}" for days, reader, book, fine in rows]
