"""借、还、续借、借阅列表与逾期列表（FR-011~FR-015），含 R-010 副本保留逻辑。"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from . import store

RULES = {"student": (3, 14, Decimal("0.50")), "staff": (10, 28, Decimal("0.20"))}
FINE_CAP = Decimal("20.00")
FINE_LIMIT = Decimal("10.00")


def _err(msg: str, code: int = 4):
    raise store.LibError(msg, code)


def _find_reader(db: dict, reader_id: str) -> dict:
    for r in db.setdefault("readers", []):
        if r["id"] == reader_id:
            return r
    _err(f"reader {reader_id} not found", 3)


def _find_book(db: dict, book_id: str) -> dict:
    for b in db.setdefault("books", []):
        if b["id"] == book_id:
            return b
    _err(f"book {book_id} not found", 3)


def _loans_of(db: dict, reader_id: str, book_id: str | None = None) -> list[dict]:
    out = []
    for l in db.setdefault("loans", []):
        if l["reader"] == reader_id and (book_id is None or l["book"] == book_id):
            out.append(l)
    return out


def _unpaid_fine(db: dict, reader_id: str) -> Decimal:
    total = Decimal("0")
    for f in db.setdefault("fines", []):
        if f["reader"] == reader_id:
            total += Decimal(f["amount"]) - Decimal(f["paid"])
    return total


def _fine_amount(rtype: str, days: int) -> Decimal:
    rate = RULES[rtype][2]
    fine = (rate * days).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if fine > FINE_CAP:
        fine = FINE_CAP
    return fine


def _on_loan(db: dict, book_id: str) -> int:
    return sum(1 for l in db.get("loans", []) if l["book"] == book_id)


def _release_copy(db: dict, book_id: str, count: int) -> list[str]:
    """R-010：空出的副本立即保留给最前的等待中预约，每保留一个输出一行。"""
    book = _find_book(db, book_id)
    lines = []
    for _ in range(count):
        hold = next((h for h in book["holds"] if h["status"] == "waiting"), None)
        if hold is None:
            break
        hold["status"] = "ready"
        lines.append(f"Held for {hold['id']}")
    return lines


def _day_str(day: date) -> str:
    return day.isoformat()


def borrow(db: dict, reader_id: str, book_id: str, day: date) -> list[str]:
    reader = _find_reader(db, reader_id)
    book = _find_book(db, book_id)
    if reader["status"] == "suspended":
        _err(f"reader {reader_id} is suspended")
    if any(l["due"] < _day_str(day) for l in _loans_of(db, reader_id)):
        _err(f"reader {reader_id} has overdue loans")
    if _unpaid_fine(db, reader_id) > FINE_LIMIT:
        _err(f"reader {reader_id} has unpaid fines over 10.00")
    limit, period, _ = RULES[reader["type"]]
    if len(_loans_of(db, reader_id)) >= limit:
        _err("loan limit reached")
    if any(l["book"] == book_id for l in _loans_of(db, reader_id)):
        _err(f"reader {reader_id} already has {book_id}")
    hold = next((h for h in book["holds"] if h["id"] == reader_id and h["status"] == "ready"), None)
    if hold is not None:
        book["holds"].remove(hold)
    else:
        available = (book["copies"] - _on_loan(db, book_id)
                     - sum(1 for h in book["holds"] if h["status"] == "ready"))
        if available <= 0:
            _err("no copies available")
    book["loans"] += 1
    due = date.fromordinal(day.toordinal() + period)
    db.setdefault("loans", []).append(
        {"reader": reader_id, "book": book_id, "borrowed": _day_str(day),
         "due": _day_str(due), "renewals": 0}
    )
    return [f"Borrowed {book_id} by {reader_id}, due {due.isoformat()}"]


def return_book(db: dict, reader_id: str, book_id: str, day: date) -> list[str]:
    reader = _find_reader(db, reader_id)
    book = _find_book(db, book_id)
    loan = next((l for l in _loans_of(db, reader_id, book_id)), None)
    if loan is None:
        _err(f"reader {reader_id} does not have {book_id}")
    if day < date.fromisoformat(loan["borrowed"]):
        _err("return date before borrow date")
    day_s = _day_str(day)
    db.setdefault("loans", []).remove(loan)
    out = [f"Returned {book_id} by {reader_id}"]
    if loan["due"] < day_s:
        days = day.toordinal() - date.fromisoformat(loan["due"]).toordinal()
        fine = _fine_amount(reader["type"], days)
        db.setdefault("fines", []).append(
            {"reader": reader_id, "book": book_id, "date": day_s,
             "amount": store.fmt_amount(fine), "paid": "0.00"}
        )
        out.append(f"Overdue {days} {'day' if days == 1 else 'days'}, fine {store.fmt_amount(fine)}")
    out.extend(_release_copy(db, book_id, 1))
    return out


def renew_loan(db: dict, reader_id: str, book_id: str, day: date) -> list[str]:
    reader = _find_reader(db, reader_id)
    book = _find_book(db, book_id)
    loan = next((l for l in _loans_of(db, reader_id, book_id)), None)
    if loan is None:
        _err(f"reader {reader_id} does not have {book_id}")
    if reader["status"] == "suspended":
        _err(f"reader {reader_id} is suspended")
    if loan["due"] < _day_str(day):
        _err("loan is overdue")
    if loan["renewals"] >= 2:
        _err("renewal limit reached")
    if book["holds"]:
        _err("book has pending holds")
    _, period, _ = RULES[reader["type"]]
    loan["due"] = _day_str(date.fromordinal(date.fromisoformat(loan["due"]).toordinal() + period))
    loan["renewals"] += 1
    return [f"Renewed {book_id} for {reader_id}, due {loan['due']}"]


def list_loans(db: dict, reader_id: str) -> list[str]:
    _find_reader(db, reader_id)
    loans = sorted(_loans_of(db, reader_id), key=lambda l: (l["due"], l["book"]))
    if not loans:
        return ["No loans"]
    books = {b["id"]: b["title"] for b in db.setdefault("books", [])}
    return [
        f"{l['book']}  {books[l['book']]}  due {l['due']}  renewed {l['renewals']}"
        for l in loans
    ]


def list_overdue(db: dict, day: date) -> list[str]:
    day_s = _day_str(day)
    overdue = []
    for l in db.setdefault("loans", []):
        if l["due"] < day_s:
            reader = _find_reader(db, l["reader"])
            days = day.toordinal() - date.fromisoformat(l["due"]).toordinal()
            fine = _fine_amount(reader["type"], days)
            overdue.append((-days, l["reader"], l["book"], days, fine))
    overdue.sort()
    if not overdue:
        return ["No overdue loans"]
    return [
        f"{reader}  {book}  {days} {'day' if days == 1 else 'days'}  {store.fmt_amount(fine)}"
        for _, reader, book, days, fine in overdue
    ]
