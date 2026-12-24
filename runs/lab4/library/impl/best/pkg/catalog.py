"""catalog：书籍登记、副本增减、查询与检索（FR-005~FR-010）。"""
from __future__ import annotations

from . import store
from .errors import BusinessError, NotFoundError, UsageError


def _parse_copies(value) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        n = value
    else:
        try:
            n = int(str(value), 10)
        except ValueError:
            raise UsageError(f"invalid copies {value}")
    if not 1 <= n <= 20:
        raise UsageError(f"invalid copies {value}")
    return n


def _require_book(db: dict, book_id: str) -> dict:
    books = db.setdefault("books", {})
    if book_id not in books:
        raise NotFoundError(f"book {book_id} not found")
    return books[book_id]


def _copies_line(book_id: str, total: int) -> str:
    word = "copy" if total == 1 else "copies"
    return f"Book {book_id} now has {total} {word}"


def add_book(db: dict, book_id: str, title: str, author: str | None = None, copies: int = 1) -> list[str]:
    n = _parse_copies(copies)
    books = db.setdefault("books", {})
    if book_id in books:
        raise BusinessError(f"book {book_id} already exists")
    books[book_id] = {
        "title": store.clean_text(title, "title"),
        "author": (author or "").strip(),
        "copies": n,
        "borrows": 0,
        "holds": [],
    }
    word = "copy" if n == 1 else "copies"
    return [f"Book {book_id} added with {n} {word}"]


def add_copies(db: dict, book_id: str, n: int) -> list[str]:
    k = _parse_copies(n)
    book = _require_book(db, book_id)
    book["copies"] += k
    lines = [_copies_line(book_id, book["copies"])]
    remaining = k
    for hold in book.get("holds", []):
        if remaining <= 0:
            break
        if hold["status"] == "waiting":
            hold["status"] = "ready"
            lines.append(f"Held for {hold['reader']}")
            remaining -= 1
    return lines


def remove_copies(db: dict, book_id: str, n: int) -> list[str]:
    k = _parse_copies(n)
    book = _require_book(db, book_id)
    available = store.available_copies(db, book_id)
    if k > available:
        raise BusinessError(f"only {available} available to remove")
    book["copies"] -= k
    return [_copies_line(book_id, book["copies"])]


def show_book(db: dict, book_id: str) -> list[str]:
    book = _require_book(db, book_id)
    total = book["copies"]
    available = store.available_copies(db, book_id)
    ready = sum(1 for h in book.get("holds", []) if h["status"] == "ready")
    on_loan = total - available - ready
    return [
        f"Book: {book_id}",
        f"Title: {book['title']}",
        f"Author: {book['author'] or '-'}",
        f"Copies: {total}",
        f"Available: {available}",
        f"On loan: {on_loan}",
        f"Holds: {len(book.get('holds', []))}",
    ]


def list_books(db: dict, available_only: bool = False) -> list[str]:
    books = db.setdefault("books", {})
    lines = []
    for book_id in sorted(books):
        book = books[book_id]
        available = store.available_copies(db, book_id)
        if available_only and available <= 0:
            continue
        lines.append(f"{book_id}  {book['title']}  {available}/{book['copies']}")
    return lines or ["No books"]


def search_books(db: dict, keyword: str) -> list[str]:
    keyword = keyword.strip()
    if not keyword:
        raise UsageError("empty keyword")
    kw = keyword.lower()
    books = db.setdefault("books", {})
    lines = []
    for book_id in sorted(books):
        book = books[book_id]
        if kw in book["title"].lower() or kw in book["author"].lower():
            lines.append(f"{book_id}  {book['title']}  {book['author'] or '-'}")
    return lines or ["No books found"]
