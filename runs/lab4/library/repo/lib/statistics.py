"""statistics：全馆统计与最受欢迎书榜（FR-024~FR-025）。"""
from __future__ import annotations

from decimal import Decimal

from .store import LibError, fmt_amount


def summary(db: dict) -> list[str]:
    readers = db.setdefault("readers", [])
    books = db.setdefault("books", [])
    loans = db.setdefault("loans", [])
    fines = db.setdefault("fines", [])

    suspended = sum(1 for r in readers if r["status"] == "suspended")
    copies = sum(b["copies"] for b in books)
    holds = sum(len(b["holds"]) for b in books)
    unpaid = sum(
        (Decimal(f["amount"]) - Decimal(f["paid"]) for f in fines),
        Decimal("0"),
    )
    return [
        f"Readers: {len(readers)} (suspended {suspended})",
        f"Books: {len(books)} (copies {copies})",
        f"Loans: {len(loans)}",
        f"Holds: {holds}",
        f"Unpaid fines: {fmt_amount(unpaid)}",
    ]


def top_books(db: dict, limit: int | None) -> list[str]:
    if limit is None:
        limit = 5
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise LibError(f"invalid limit {limit}", 2)

    entries = [(b["id"], b["title"], int(b.get("loans", 0))) for b in db.setdefault("books", [])]
    entries = [e for e in entries if e[2] > 0]
    if not entries:
        return ["No loans yet"]

    entries.sort(key=lambda e: (-e[2], e[0]))
    ranks = [0] * len(entries)
    i = 0
    while i < len(entries):
        j = i
        while j + 1 < len(entries) and entries[j + 1][2] == entries[i][2]:
            j += 1
        for k in range(i, j + 1):
            ranks[k] = i + 1
        i = j + 1
    return [f"{ranks[i]}  {bid}  {title}  {count}"
            for i, (bid, title, count) in enumerate(entries[:limit])]
