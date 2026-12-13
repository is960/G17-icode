"""fines：罚款记录列表与缴纳（FR-019~FR-020）。"""
from __future__ import annotations

from decimal import Decimal

from . import readers
from .errors import BusinessError


def _records(db: dict, reader_id: str) -> list:
    return db.setdefault("fines", {}).get(reader_id, [])


def unpaid_total(db: dict, reader_id: str) -> Decimal:
    return sum((r["amount"] - r["paid"] for r in _records(db, reader_id)), Decimal("0"))


def list_fines(db: dict, reader_id: str) -> list[str]:
    readers.validate_id(reader_id)
    readers.get_reader(db, reader_id)
    recs = _records(db, reader_id)
    if not recs:
        return ["No fines"]
    lines = [f"{r['date']}  {r['book']}  {r['amount']:.2f}" for r in recs]
    lines.append(f"Total unpaid: {unpaid_total(db, reader_id):.2f}")
    return lines


def pay(db: dict, reader_id: str, amount: Decimal) -> list[str]:
    readers.validate_id(reader_id)
    readers.get_reader(db, reader_id)
    total = unpaid_total(db, reader_id)
    if total <= 0:
        raise BusinessError("no unpaid fines")
    if amount > total:
        raise BusinessError("amount exceeds unpaid fines")
    left = amount
    for r in _records(db, reader_id):
        if left <= 0:
            break
        take = min(left, r["amount"] - r["paid"])
        r["paid"] += take
        left -= take
    return [f"Paid {amount:.2f}, remaining {total - amount:.2f}"]
