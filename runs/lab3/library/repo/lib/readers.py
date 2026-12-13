"""readers：读者登记、查询、停用/启用、列表（FR-001~FR-004）。"""
from __future__ import annotations

from decimal import Decimal

from .errors import BusinessError, NotFoundError, clean_text, validate_id

def get_reader(db: dict, reader_id: str) -> dict:
    rid = validate_id(reader_id)
    for r in db.setdefault("readers", []):
        if r["id"] == rid:
            return r
    raise NotFoundError(f"reader {rid} not found")

def add_reader(db: dict, reader_id: str, name: str, rtype: str) -> list[str]:
    rid = validate_id(reader_id)
    name = clean_text(name, "name")
    readers = db.setdefault("readers", [])
    if any(r["id"] == rid for r in readers):
        raise BusinessError(f"reader {rid} already exists")
    readers.append({"id": rid, "name": name, "type": rtype, "status": "active"})
    return [f"Reader {rid} added"]

def _fines_total(db: dict, reader_id: str) -> Decimal:
    total = Decimal("0")
    for f in db.get("fines", {}).get(reader_id, []):
        total += Decimal(str(f["amount"])) - Decimal(str(f["paid"]))
    return total

def _fmt(amount: Decimal) -> str:
    return f"{amount:.2f}"

def show_reader(db: dict, reader_id: str) -> list[str]:
    r = get_reader(db, reader_id)
    loans = sum(1 for l in db.get("loans", []) if l["reader"] == r["id"] and l.get("returned") is None)
    return [
        f"Reader: {r['id']}",
        f"Name: {r['name']}",
        f"Type: {r['type']}",
        f"Loans: {loans}",
        f"Fines: {_fmt(_fines_total(db, r['id']))}",
        f"Status: {r['status']}",
    ]

def set_status(db: dict, reader_id: str, status: str) -> list[str]:
    r = get_reader(db, reader_id)
    r["status"] = status
    if status == "suspended":
        return [f"Reader {r['id']} suspended"]
    return [f"Reader {r['id']} activated"]

def list_readers(db: dict) -> list[str]:
    readers = sorted(db.get("readers", []), key=lambda r: r["id"])
    if not readers:
        return ["No readers"]
    return [f"{r['id']}  {r['name']}  {r['type']}  {r['status']}" for r in readers]
