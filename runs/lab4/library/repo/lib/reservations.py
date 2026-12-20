"""reservations：预约、取消与预约队列列表（FR-016~FR-018）。"""
from __future__ import annotations

from . import store


def _find_reader(db: dict, reader_id: str) -> dict:
    for reader in db.setdefault("readers", []):
        if reader["id"] == reader_id:
            return reader
    raise store.LibError(f"reader {reader_id} not found", 3)


def _find_book(db: dict, book_id: str) -> dict:
    for book in db.setdefault("books", []):
        if book["id"] == book_id:
            return book
    raise store.LibError(f"book {book_id} not found", 3)


def _on_loan(db: dict, book_id: str) -> int:
    return sum(1 for l in db.get("loans", []) if l["book"] == book_id)


def _available(db: dict, book: dict) -> int:
    ready = sum(1 for hold in book["holds"] if hold["status"] == "ready")
    return book["copies"] - _on_loan(db, book["id"]) - ready


def add_hold(db: dict, reader_id: str, book_id: str) -> list[str]:
    reader = _find_reader(db, reader_id)
    book = _find_book(db, book_id)
    if reader["status"] == "suspended":
        raise store.LibError(f"reader {reader_id} is suspended", 4)
    for loan in db.setdefault("loans", []):
        if loan["reader"] == reader_id and loan["book"] == book_id:
            raise store.LibError(f"reader {reader_id} already has {book_id}", 4)
    if any(hold["id"] == reader_id for hold in book["holds"]):
        raise store.LibError(f"reader {reader_id} already holds {book_id}", 4)
    if _available(db, book) > 0:
        raise store.LibError("copies available, borrow instead", 4)
    book["holds"].append({"id": reader_id, "status": "waiting"})
    return [f"Hold placed for {reader_id} on {book_id}, position {len(book['holds'])}"]


def cancel_hold(db: dict, reader_id: str, book_id: str) -> list[str]:
    _find_reader(db, reader_id)
    book = _find_book(db, book_id)
    hold = next((h for h in book["holds"] if h["id"] == reader_id), None)
    if hold is None:
        raise store.LibError(f"reader {reader_id} has no hold on {book_id}", 4)
    lines = [f"Hold cancelled for {reader_id} on {book_id}"]
    book["holds"].remove(hold)
    if hold["status"] == "ready":
        for h in book["holds"]:
            if h["status"] == "waiting":
                h["status"] = "ready"
                lines.append(f"Held for {h['id']}")
                break
    return lines


def list_holds(db: dict, book_id: str) -> list[str]:
    book = _find_book(db, book_id)
    lines = [
        f"{position}  {hold['id']}  {hold['status']}"
        for position, hold in enumerate(book["holds"], 1)
    ]
    return lines or ["No holds"]
