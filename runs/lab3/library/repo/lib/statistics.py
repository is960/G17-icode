"""全馆统计与最受欢迎书目（FR-024~FR-025）。"""
from __future__ import annotations

from decimal import Decimal

from lib.errors import UsageError


def total_holds(db: dict) -> int:
    return sum(len(q) for q in db.get("holds", {}).values())


def stats(db: dict) -> list[str]:
    readers = db.get("readers", [])
    suspended = sum(1 for r in readers if r.get("status") == "suspended")
    books = db.get("books", [])
    copies = sum(b.get("copies", 0) for b in books)
    loans = sum(1 for l in db.get("loans", []) if not l.get("returned"))
    fines = Decimal("0")
    for entries in db.get("fines", {}).values():
        for f in entries:
            fines += f["amount"] - f["paid"]
    return [
        f"Readers: {len(readers)} (suspended {suspended})",
        f"Books: {len(books)} (copies {copies})",
        f"Loans: {loans}",
        f"Holds: {total_holds(db)}",
        f"Unpaid fines: {fines:.2f}",
    ]


def top(db: dict, limit: int) -> list[str]:
    try:
        n = int(str(limit), 10)
    except ValueError:
        n = None
    if n is None or n <= 0:
        raise UsageError(f"invalid limit {limit}")
    titles = {b["id"]: b["title"] for b in db.get("books", [])}
    counts: dict[str, int] = {}
    for loan in db.get("loans", []):
        counts[loan["book"]] = counts.get(loan["book"], 0) + 1
    if not counts:
        return ["No loans yet"]
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
    lines = []
    prev_count = None
    prev_rank = 0
    for i, (book_id, count) in enumerate(ordered, 1):
        if count != prev_count:
            prev_rank = i
            prev_count = count
        lines.append(f"{prev_rank}  {book_id}  {titles.get(book_id, book_id)}  {count}")
    return lines
