"""fines：罚款记录列表与缴款（FR-019~FR-020）。"""
from __future__ import annotations

from decimal import Decimal

from . import store


def _find_reader(db: dict, reader_id: str) -> dict | None:
    for reader in db.get("readers", []):
        if reader["id"] == reader_id:
            return reader
    return None


def _reader_fines(db: dict, reader_id: str) -> list[dict]:
    return [f for f in db.get("fines", []) if f["reader"] == reader_id]


def _unpaid(fines: list[dict]) -> Decimal:
    return sum(
        (Decimal(f["amount"]) - Decimal(f["paid"]) for f in fines),
        Decimal("0"),
    )


def list_fines(db: dict, reader_id: str) -> list[str]:
    db.setdefault("fines", [])
    if _find_reader(db, reader_id) is None:
        raise store.LibError(f"reader {reader_id} not found", code=3)
    fines = _reader_fines(db, reader_id)
    if not fines:
        return ["No fines"]
    lines = [
        f"{f['date']}  {f['book']}  {store.fmt_amount(Decimal(f['amount']))}"
        for f in fines
    ]
    lines.append(f"Total unpaid: {store.fmt_amount(_unpaid(fines))}")
    return lines


def pay_fine(db: dict, reader_id: str, amount: Decimal) -> list[str]:
    db.setdefault("fines", [])
    if _find_reader(db, reader_id) is None:
        raise store.LibError(f"reader {reader_id} not found", code=3)
    fines = _reader_fines(db, reader_id)
    unpaid = _unpaid(fines)
    if unpaid == 0:
        raise store.LibError("no unpaid fines", code=4)
    if amount > unpaid:
        raise store.LibError("amount exceeds unpaid fines", code=4)
    for fine in fines:
        if amount <= 0:
            break
        remaining = Decimal(fine["amount"]) - Decimal(fine["paid"])
        pay = min(amount, remaining)
        fine["paid"] = str(Decimal(fine["paid"]) + pay)
        amount -= pay
    return [f"Paid {store.fmt_amount(unpaid - _unpaid(fines))}, remaining {store.fmt_amount(_unpaid(fines))}"]
