"""reservations：预约、取消预约、预约队列列表（FR-016~FR-018）。"""
from __future__ import annotations

from . import catalog, readers
from .errors import BusinessError, validate_id


def _reserve_first_waiting(db: dict, book_id: str) -> list[str]:
    lines = []
    for entry in db["holds"].get(book_id, []):
        if entry["state"] == "waiting":
            entry["state"] = "ready"
            lines.append(f"Held for {entry['reader']}")
            break
    return lines


def hold(db: dict, reader_id: str, book_id: str) -> list[str]:
    reader_id = validate_id(reader_id)
    book_id = validate_id(book_id)
    reader = readers.get_reader(db, reader_id)
    catalog.get_book(db, book_id)
    if reader["status"] == "suspended":
        raise BusinessError(f"reader {reader_id} is suspended")
    if any(l["reader"] == reader_id and l["book"] == book_id
           and "returned" not in l for l in db.get("loans", [])):
        raise BusinessError(f"reader {reader_id} already has {book_id}")
    queue = db.setdefault("holds", {}).setdefault(book_id, [])
    if any(e["reader"] == reader_id for e in queue):
        raise BusinessError(f"reader {reader_id} already holds {book_id}")
    if catalog.available_copies(db, book_id) > 0:
        raise BusinessError("copies available, borrow instead")
    queue.append({"reader": reader_id, "state": "waiting"})
    return [f"Hold placed for {reader_id} on {book_id}, position {len(queue)}"]


def unhold(db: dict, reader_id: str, book_id: str) -> list[str]:
    reader_id = validate_id(reader_id)
    book_id = validate_id(book_id)
    readers.get_reader(db, reader_id)
    catalog.get_book(db, book_id)
    queue = db.get("holds", {}).get(book_id, [])
    entry = next((e for e in queue if e["reader"] == reader_id), None)
    if entry is None:
        raise BusinessError(f"reader {reader_id} has no hold on {book_id}")
    queue.remove(entry)
    lines = [f"Hold cancelled for {reader_id} on {book_id}"]
    if entry["state"] == "ready":
        lines.extend(_reserve_first_waiting(db, book_id))
    return lines


def list_holds(db: dict, book_id: str) -> list[str]:
    book_id = validate_id(book_id)
    catalog.get_book(db, book_id)
    queue = db.get("holds", {}).get(book_id, [])
    if not queue:
        return ["No holds"]
    return [f"{i}  {e['reader']}  {e['state']}" for i, e in enumerate(queue, 1)]
