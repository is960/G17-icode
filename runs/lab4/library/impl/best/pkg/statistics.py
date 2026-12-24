"""statistics：全馆统计与最受欢迎的书（FR-024~FR-025）。"""
from __future__ import annotations

from decimal import Decimal

from . import store
from .errors import UsageError


def overall_stats(db: dict) -> list[str]:
    readers = db.setdefault("readers", {})
    books = db.setdefault("books", {})
    loans = db.setdefault("loans", [])
    suspended = sum(1 for r in readers.values() if r["status"] == "suspended")
    copies = sum(b["copies"] for b in books.values())
    holds = sum(len(b["holds"]) for b in books.values())
    fines = total_unpaid_fines(db)
    return [
        f"Readers: {len(readers)} (suspended {suspended})",
        f"Books: {len(books)} (copies {copies})",
        f"Loans: {len(loans)}",
        f"Holds: {holds}",
        f"Unpaid fines: {fines:.2f}",
    ]


def total_unpaid_fines(db: dict) -> Decimal:
    total = Decimal("0")
    for reader_id in db.setdefault("readers", {}):
        total += store.unpaid_fines(db, reader_id)
    return total


def top_books(db: dict, limit: int = 5) -> list[str]:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise UsageError(f"invalid limit {limit}")
    books = db.setdefault("books", {})
    counted = sorted(
        ((bid, b["title"], b["borrows"]) for bid, b in books.items() if b["borrows"] > 0),
        key=lambda t: (-t[2], t[0]),
    )
    if not counted:
        return ["No loans yet"]
    lines = []
    prev_count = None
    rank = 0
    for i, (bid, title, count) in enumerate(counted[:limit], start=1):
        if count != prev_count:
            rank = i
            prev_count = count
        lines.append(f"{rank}  {bid}  {title}  {count}")
    return lines
