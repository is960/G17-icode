"""catalog：书的登记、副本增减、查询、列表与检索（FR-005~FR-010）。"""
from __future__ import annotations

from . import store


def _err(msg: str, code: int) -> None:
    raise store.LibError(msg, code)


def _check_n(n: int) -> None:
    if not isinstance(n, int) or not 1 <= n <= 20:
        _err(f"invalid copies {n}", 2)


def _find(db: dict, book_id: str) -> dict:
    for book in db.get("books", []):
        if book["id"] == book_id:
            return book
    _err(f"book {book_id} not found", 3)
    return {}


def _on_loan(db: dict, book_id: str) -> int:
    return sum(1 for l in db.get("loans", []) if l["book"] == book_id)


def _available(db: dict, book: dict) -> int:
    held = sum(1 for h in book["holds"] if h["status"] == "ready")
    return book["copies"] - _on_loan(db, book["id"]) - held


def _author(book: dict) -> str:
    return book["author"] if book["author"] else "-"


def _copies_word(n: int) -> str:
    return "copy" if n == 1 else "copies"


def _now_has(book: dict) -> list[str]:
    n = book["copies"]
    return [f"Book {book['id']} now has {n} {_copies_word(n)}"]


def add_book(db: dict, book_id: str, title: str, author: str, copies: int) -> list[str]:
    book_id = store.parse_id(book_id)
    title = store.validate_text(title, "title")
    author = (author or "").strip()
    _check_n(copies)
    books = db.setdefault("books", [])
    if any(b["id"] == book_id for b in books):
        _err(f"book {book_id} already exists", 4)
    books.append({
        "id": book_id,
        "title": title,
        "author": author,
        "copies": copies,
        "loans": 0,
        "holds": [],
    })
    return [f"Book {book_id} added with {copies} {_copies_word(copies)}"]


def add_copies(db: dict, book_id: str, n: int) -> list[str]:
    book_id = store.parse_id(book_id)
    _check_n(n)
    book = _find(db, book_id)
    book["copies"] += n
    lines = _now_has(book)
    while n > 0:
        pending = next((h for h in book["holds"] if h["status"] == "waiting"), None)
        if pending is None:
            break
        pending["status"] = "ready"
        n -= 1
        lines.append(f"Held for {pending['id']}")
    return lines


def remove_copies(db: dict, book_id: str, n: int) -> list[str]:
    book_id = store.parse_id(book_id)
    _check_n(n)
    book = _find(db, book_id)
    avail = _available(db, book)
    if n > avail:
        _err(f"only {avail} available to remove", 4)
    book["copies"] -= n
    return _now_has(book)


def show_book(db: dict, book_id: str) -> list[str]:
    book_id = store.parse_id(book_id)
    book = _find(db, book_id)
    return [
        f"Book: {book['id']}",
        f"Title: {book['title']}",
        f"Author: {_author(book)}",
        f"Copies: {book['copies']}",
        f"Available: {_available(db, book)}",
        f"On loan: {_on_loan(db, book['id'])}",
        f"Holds: {len(book['holds'])}",
    ]


def list_books(db: dict, available_only: bool) -> list[str]:
    books = sorted(db.get("books", []), key=lambda b: b["id"])
    if available_only:
        books = [b for b in books if _available(db, b) > 0]
    if not books:
        return ["No books"]
    return [f"{b['id']}  {b['title']}  {_available(db, b)}/{b['copies']}" for b in books]


def search_books(db: dict, keyword: str) -> list[str]:
    kw = keyword.strip().lower()
    if not kw:
        _err("empty keyword", 2)
    books = sorted(db.get("books", []), key=lambda b: b["id"])
    hits = [
        b for b in books
        if kw in b["title"].lower() or kw in (b["author"] or "").lower()
    ]
    if not hits:
        return ["No books found"]
    return [f"{b['id']}  {b['title']}  {_author(b)}" for b in hits]
