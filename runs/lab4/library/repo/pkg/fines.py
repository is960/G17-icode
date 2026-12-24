"""罚款列表与缴纳（FR-019~FR-020）。"""
from __future__ import annotations

from decimal import Decimal

from . import errors, store

TWO_PLACES = Decimal("0.01")


def _fmt(amount: Decimal) -> str:
    return f"{amount.quantize(TWO_PLACES):.2f}"


def _fines(db: dict, reader_id: str) -> list[dict]:
    store.parse_id(reader_id)
    readers = db.setdefault("readers", {})
    if reader_id not in readers:
        raise errors.NotFoundError(f"reader {reader_id} not found")
    return readers[reader_id].setdefault("fines", [])


def _display_amount(f: dict) -> Decimal:
    return Decimal(f["amount"])


def list_fines(db: dict, reader_id: str) -> list[str]:
    fines = _fines(db, reader_id)
    if not fines:
        return ["No fines"]
    lines = [f"{f['returned']}  {f['book']}  {_fmt(_display_amount(f))}" for f in fines]
    lines.append(f"Total unpaid: {_fmt(store.unpaid_fines(db, reader_id))}")
    return lines


def total_fines(db: dict, reader_id: str) -> Decimal:
    fines = _fines(db, reader_id)
    return sum((Decimal(f["amount"]) for f in fines), Decimal("0"))


def pay_fine(db: dict, reader_id: str, amount: str) -> list[str]:
    fines = _fines(db, reader_id)
    paid = store.parse_amount(amount)
    unpaid = store.unpaid_fines(db, reader_id)
    if unpaid == 0:
        raise errors.BusinessError("no unpaid fines")
    if paid > unpaid:
        raise errors.BusinessError("amount exceeds unpaid fines")
    remaining = paid
    for f in fines:
        if f["paid"] or remaining <= 0:
            continue
        value = Decimal(f["amount"])
        if value <= remaining:
            f["paid"] = True
            remaining -= value
        else:
            f["amount"] = _fmt(value - remaining)
            remaining = Decimal("0")
    left = store.unpaid_fines(db, reader_id)
    return [f"Paid {_fmt(paid)}, remaining {_fmt(left)}"]
