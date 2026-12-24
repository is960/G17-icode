"""借书、还书、续借与借阅/逾期列表（FR-011~FR-015）。"""
from __future__ import annotations

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from . import store
from .errors import BusinessError, NotFoundError

RULES = {"student": (3, 14, Decimal("0.50")), "staff": (10, 28, Decimal("0.20"))}
CENT = Decimal("0.01")


def _get_reader(db, reader_id):
    try:
        return db.setdefault("readers", {})[reader_id]
    except KeyError:
        raise NotFoundError(f"reader {reader_id} not found")


def _get_book(db, book_id):
    try:
        return db.setdefault("books", {})[book_id]
    except KeyError:
        raise NotFoundError(f"book {book_id} not found")


def _find_loan(db, reader_id, book_id):
    for loan in db.setdefault("loans", []):
        if loan["reader"] == reader_id and loan["book"] == book_id:
            return loan
    return None


def _waiting_holds(book):
    return [h for h in book.get("holds", []) if h["status"] == "waiting"]


def borrow(db: dict, reader_id: str, book_id: str, date: str) -> list[str]:
    reader = _get_reader(db, reader_id)
    book = _get_book(db, book_id)
    d = store.parse_date(date)
    limit, period, _rate = RULES[reader["type"]]
    if reader["status"] == "suspended":
        raise BusinessError(f"reader {reader_id} is suspended")
    if any(store.parse_date(l["due"]) < d for l in db.setdefault("loans", []) if l["reader"] == reader_id):
        raise BusinessError(f"reader {reader_id} has overdue loans")
    if store.unpaid_fines(db, reader_id) > Decimal("10.00"):
        raise BusinessError(f"reader {reader_id} has unpaid fines over 10.00")
    if sum(1 for l in db["loans"] if l["reader"] == reader_id) >= limit:
        raise BusinessError("loan limit reached")
    if _find_loan(db, reader_id, book_id) is not None:
        raise BusinessError(f"reader {reader_id} already has {book_id}")
    ready = next((h for h in book.get("holds", []) if h["status"] == "ready" and h["reader"] == reader_id), None)
    if ready is not None:
        book["holds"].remove(ready)
    elif store.available_copies(db, book_id) == 0:
        raise BusinessError("no copies available")
    due = (d + timedelta(days=period)).isoformat()
    db["loans"].append({"reader": reader_id, "book": book_id, "borrowed": date, "due": due, "renewals": 0})
    book["borrows"] = book.get("borrows", 0) + 1
    return [f"Borrowed {book_id} by {reader_id}, due {due}"]


def return_book(db: dict, reader_id: str, book_id: str, date: str) -> list[str]:
    loan = _find_loan(db, reader_id, book_id)
    if loan is None:
        raise BusinessError(f"reader {reader_id} does not have {book_id}")
    d = store.parse_date(date)
    if d < store.parse_date(loan["borrowed"]):
        raise BusinessError("return date before borrow date")
    lines = [f"Returned {book_id} by {reader_id}"]
    due = store.parse_date(loan["due"])
    if d > due:
        days = (d - due).days
        _, _, rate = RULES[_get_reader(db, reader_id)["type"]]
        amount = min(Decimal(days) * rate, Decimal("20.00")).quantize(CENT, rounding=ROUND_HALF_UP)
        _get_reader(db, reader_id)["fines"].append(
            {"returned": date, "book": book_id, "amount": f"{amount:.2f}", "paid": False})
        lines.append(f"Overdue {days} day{'s' if days != 1 else ''}, fine {amount:.2f}")
    db["loans"].remove(loan)
    book = _get_book(db, book_id)
    waiting = next((h for h in book.get("holds", []) if h["status"] == "waiting"), None)
    if waiting is not None:
        waiting["status"] = "ready"
        lines.append(f"Held for {waiting['reader']}")
    return lines


def renew(db: dict, reader_id: str, book_id: str, date: str) -> list[str]:
    loan = _find_loan(db, reader_id, book_id)
    if loan is None:
        raise BusinessError(f"reader {reader_id} does not have {book_id}")
    d = store.parse_date(date)
    reader = _get_reader(db, reader_id)
    if reader["status"] == "suspended":
        raise BusinessError(f"reader {reader_id} is suspended")
    if d > store.parse_date(loan["due"]):
        raise BusinessError("loan is overdue")
    if loan["renewals"] >= 2:
        raise BusinessError("renewal limit reached")
    if _waiting_holds(_get_book(db, book_id)):
        raise BusinessError("book has pending holds")
    _, period, _rate = RULES[reader["type"]]
    due = (store.parse_date(loan["due"]) + timedelta(days=period)).isoformat()
    loan["due"] = due
    loan["renewals"] += 1
    return [f"Renewed {book_id} for {reader_id}, due {due}"]


def list_loans(db: dict, reader_id: str) -> list[str]:
    _get_reader(db, reader_id)
    loans = [l for l in db.setdefault("loans", []) if l["reader"] == reader_id]
    if not loans:
        return ["No loans"]
    return [
        f"{l['book']}  {_get_book(db, l['book'])['title']}  due {l['due']}  renewed {l['renewals']}"
        for l in sorted(loans, key=lambda l: (l["due"], l["book"]))
    ]


def list_overdue(db: dict, date: str) -> list[str]:
    d = store.parse_date(date)
    rows = []
    for l in db.setdefault("loans", []):
        due = store.parse_date(l["due"])
        if d <= due:
            continue
        days = (d - due).days
        _, _, rate = RULES[_get_reader(db, l["reader"])["type"]]
        fine = min(Decimal(days) * rate, Decimal("20.00")).quantize(CENT, rounding=ROUND_HALF_UP)
        rows.append((l["reader"], l["book"], days, fine))
    if not rows:
        return ["No overdue loans"]
    rows.sort(key=lambda r: (-r[2], r[0], r[1]))
    return [f"{r}  {b}  {days} day{'s' if days != 1 else ''}  {fine:.2f}" for r, b, days, fine in rows]
