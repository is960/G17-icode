"""catalog：书目登记、副本增减、查询、列表与检索（FR-005~FR-010）。"""
from __future__ import annotations

from .errors import UsageError, NotFoundError, BusinessError, validate_id, clean_text


def _books(db: dict) -> list:
    return db.setdefault("books", [])


def _parse_copies(value) -> int:
    if isinstance(value, str):
        try:
            value = int(value, 10)
        except ValueError:
            pass
    if not isinstance(value, int) or not (1 <= value <= 20):
        raise UsageError(f"invalid copies {value}")
    return value


def _on_loan(db: dict, book_id: str) -> int:
    return sum(1 for loan in db.setdefault("loans", [])
               if loan["book"] == book_id and "returned" not in loan)


def _held(db: dict, book_id: str) -> int:
    return sum(1 for h in db.setdefault("holds", {}).get(book_id, []) if h["state"] == "ready")


def _hold_next(db: dict, book_id: str, count: int) -> list[str]:
    lines = []
    for h in db.setdefault("holds", {}).get(book_id, []):
        if count <= 0:
            break
        if h["state"] == "waiting":
            h["state"] = "ready"
            lines.append(f"Held for {h['reader']}")
            count -= 1
    return lines


def get_book(db: dict, book_id: str) -> dict:
    for book in _books(db):
        if book["id"] == book_id:
            return book
    raise NotFoundError(f"book {book_id} not found")


def available_copies(db: dict, book_id: str) -> int:
    return get_book(db, book_id)["copies"] - _on_loan(db, book_id) - _held(db, book_id)


def add_book(db: dict, book_id: str, title: str, author: str | None, copies: int) -> list[str]:
    book_id = validate_id(book_id)
    title = clean_text(title, "title")
    author = clean_text(author, "author") if author is not None else None
    n = _parse_copies(copies)
    if any(b["id"] == book_id for b in _books(db)):
        raise BusinessError(f"book {book_id} already exists")
    _books(db).append({"id": book_id, "title": title, "author": author or "", "copies": n})
    return [f"Book {book_id} added with {n} " + ("copy" if n == 1 else "copies")]


def add_copies(db: dict, book_id: str, n: int) -> list[str]:
    book_id = validate_id(book_id)
    n = _parse_copies(n)
    book = get_book(db, book_id)
    book["copies"] += n
    lines = [f"Book {book_id} now has {book['copies']} "
             + ("copy" if book["copies"] == 1 else "copies")]
    lines += _hold_next(db, book_id, n)
    return lines


def remove_copies(db: dict, book_id: str, n: int) -> list[str]:
    book_id = validate_id(book_id)
    n = _parse_copies(n)
    book = get_book(db, book_id)
    avail = available_copies(db, book_id)
    if n > avail:
        raise BusinessError(f"only {avail} available to remove")
    book["copies"] -= n
    return [f"Book {book_id} now has {book['copies']} "
            + ("copy" if book["copies"] == 1 else "copies")]


def show_book(db: dict, book_id: str) -> list[str]:
    book_id = validate_id(book_id)
    book = get_book(db, book_id)
    holds = db.setdefault("holds", {}).get(book_id, [])
    return [
        f"Book: {book['id']}",
        f"Title: {book['title']}",
        f"Author: {book['author'] or '-'}",
        f"Copies: {book['copies']}",
        f"Available: {available_copies(db, book['id'])}",
        f"On loan: {_on_loan(db, book['id'])}",
        f"Holds: {len(holds)}",
    ]


def list_books(db: dict, available_only: bool) -> list[str]:
    lines = []
    for book in sorted(_books(db), key=lambda b: b["id"]):
        avail = available_copies(db, book["id"])
        if available_only and avail <= 0:
            continue
        lines.append(f"{book['id']}  {book['title']}  {avail}/{book['copies']}")
    return lines or ["No books"]


def search_books(db: dict, keyword: str) -> list[str]:
    keyword = keyword.strip()
    if not keyword:
        raise UsageError("empty keyword")
    key = keyword.lower()
    lines = []
    for book in sorted(_books(db), key=lambda b: b["id"]):
        if key in book["title"].lower() or key in book["author"].lower():
            lines.append(f"{book['id']}  {book['title']}  {book['author'] or '-'}")
    return lines or ["No books found"]
