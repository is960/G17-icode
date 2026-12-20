"""readers：读者登记、查询、停启用与列表（FR-001~FR-004）。"""
from __future__ import annotations

from decimal import Decimal

from . import store


def _find(db: dict, reader_id: str):
    for r in db.get("readers", []):
        if r["id"] == reader_id:
            return r
    raise store.LibError(f"reader {reader_id} not found", 3)


def add_reader(db: dict, reader_id: str, name: str, rtype: str) -> list[str]:
    readers = db.setdefault("readers", [])
    store.parse_id(reader_id)
    name = store.validate_text(name, "name")
    if any(r["id"] == reader_id for r in readers):
        raise store.LibError(f"reader {reader_id} already exists", 4)
    readers.append({"id": reader_id, "name": name, "type": rtype, "status": "active"})
    return [f"Reader {reader_id} added"]


def show_reader(db: dict, reader_id: str) -> list[str]:
    r = _find(db, reader_id)
    loans = sum(1 for l in db.get("loans", []) if l["reader"] == reader_id)
    fines = sum((store.parse_amount(f["amount"]) - store.parse_amount(f["paid"])
                 for f in db.get("fines", []) if f["reader"] == reader_id), Decimal("0"))
    return [
        f"Reader: {r['id']}",
        f"Name: {r['name']}",
        f"Type: {r['type']}",
        f"Loans: {loans}",
        f"Fines: {store.fmt_amount(fines)}",
        f"Status: {r['status']}",
    ]


def set_status(db: dict, reader_id: str, status: str) -> None:
    r = _find(db, reader_id)
    r["status"] = "active" if status in ("activate", "active") else "suspended"


def list_readers(db: dict) -> list[str]:
    readers = db.get("readers", [])
    if not readers:
        return ["No readers"]
    return [f"{r['id']}  {r['name']}  {r['type']}  {r['status']}"
            for r in sorted(readers, key=lambda r: r["id"])]
