"""readers：读者登记、查询与状态变更（FR-001~FR-004）。"""
from __future__ import annotations

from .errors import BusinessError, NotFoundError
from .store import unpaid_fines


def _reader(db: dict, reader_id: str) -> dict:
    readers = db.setdefault("readers", {})
    if reader_id not in readers:
        raise NotFoundError(f"reader {reader_id} not found")
    return readers[reader_id]


def add_reader(db: dict, reader_id: str, name: str, reader_type: str = "student") -> list[str]:
    readers = db.setdefault("readers", {})
    if reader_id in readers:
        raise BusinessError(f"reader {reader_id} already exists")
    readers[reader_id] = {"name": name, "type": reader_type, "status": "active", "fines": []}
    return [f"Reader {reader_id} added"]


def show_reader(db: dict, reader_id: str) -> list[str]:
    r = _reader(db, reader_id)
    loans = sum(1 for l in db.get("loans", []) if l["reader"] == reader_id)
    fines = unpaid_fines(db, reader_id)
    return [
        f"Reader: {reader_id}",
        f"Name: {r['name']}",
        f"Type: {r['type']}",
        f"Loans: {loans}",
        f"Fines: {fines:.2f}",
        f"Status: {r['status']}",
    ]


def set_status(db: dict, reader_id: str, status: str) -> list[str]:
    r = _reader(db, reader_id)
    r["status"] = status
    word = "suspended" if status == "suspended" else "activated"
    return [f"Reader {reader_id} {word}"]


def list_readers(db: dict) -> list[str]:
    readers = db.get("readers", {})
    if not readers:
        return ["No readers"]
    return [
        f"{rid}  {readers[rid]['name']}  {readers[rid]['type']}  {readers[rid]['status']}"
        for rid in sorted(readers)
    ]
