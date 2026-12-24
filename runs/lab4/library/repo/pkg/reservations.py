"""预约、取消与预约队列（FR-016~FR-018）。"""
from __future__ import annotations

from . import errors, store


def _reader(db: dict, reader_id: str) -> dict:
    reader = db.setdefault("readers", {}).get(reader_id)
    if reader is None:
        raise errors.NotFoundError(f"reader {reader_id} not found")
    return reader


def _book(db: dict, book_id: str) -> dict:
    book = db.setdefault("books", {}).get(book_id)
    if book is None:
        raise errors.NotFoundError(f"book {book_id} not found")
    return book


def hold(db: dict, reader_id: str, book_id: str) -> list[str]:
    reader = _reader(db, reader_id)
    book = _book(db, book_id)
    if reader["status"] == "suspended":
        raise errors.BusinessError(f"reader {reader_id} is suspended")
    if any(loan["reader"] == reader_id and loan["book"] == book_id
           for loan in db.setdefault("loans", [])):
        raise errors.BusinessError(f"reader {reader_id} already has {book_id}")
    holds = book.setdefault("holds", [])
    if any(h["reader"] == reader_id for h in holds):
        raise errors.BusinessError(f"reader {reader_id} already holds {book_id}")
    if store.available_copies(db, book_id) > 0:
        raise errors.BusinessError("copies available, borrow instead")
    holds.append({"reader": reader_id, "status": "waiting"})
    return [f"Hold placed for {reader_id} on {book_id}, position {len(holds)}"]


def unhold(db: dict, reader_id: str, book_id: str) -> list[str]:
    _reader(db, reader_id)
    book = _book(db, book_id)
    holds = book.setdefault("holds", [])
    index = next((i for i, h in enumerate(holds) if h["reader"] == reader_id), None)
    if index is None:
        raise errors.BusinessError(f"reader {reader_id} has no hold on {book_id}")
    hold = holds.pop(index)
    lines = [f"Hold cancelled for {reader_id} on {book_id}"]
    if hold["status"] == "ready":
        waiting = next((h for h in holds if h["status"] == "waiting"), None)
        if waiting is not None:
            waiting["status"] = "ready"
            lines.append(f"Held for {waiting['reader']}")
    return lines


def list_holds(db: dict, book_id: str) -> list[str]:
    _book(db, book_id)
    holds = db["books"][book_id].get("holds", [])
    if not holds:
        return ["No holds"]
    return [f"{i}  {h['reader']}  {h['status']}" for i, h in enumerate(holds, 1)]
