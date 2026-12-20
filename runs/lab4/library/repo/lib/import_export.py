"""import_export：读者/书 CSV 导入与借阅 CSV 导出（FR-021~FR-023）。"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

from . import store
from .readers import add_reader
from .catalog import add_book


def _read_rows(path: Path, header: tuple[str, ...]) -> list[tuple[int, list[str]]]:
    if not path.exists():
        raise store.LibError(f"file not found: {path}", 3)
    with path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        first = next(reader, None)
        if first is None or tuple(c.strip() for c in first) != header:
            raise store.LibError("bad header", 2)
        return [(i, row) for i, row in enumerate(reader, start=2)]


def _skip(lineno: int, reason: str) -> None:
    sys.stderr.write(f"line {lineno}: {reason}\n")


def import_readers(db: dict, path: Path) -> list[str]:
    db.setdefault("readers", [])
    imported = skipped = 0
    seen = {r["id"] for r in db["readers"]}
    for lineno, row in _read_rows(path, ("id", "name", "type")):
        if not row:
            continue
        if len(row) != 3:
            _skip(lineno, "wrong number of fields")
            skipped += 1
            continue
        rid, name, rtype = (c.strip() for c in row)
        reason = None
        try:
            store.parse_id(rid)
        except store.LibError:
            reason = "invalid id"
        if reason is None:
            try:
                name = store.validate_text(name, "name")
            except store.LibError as e:
                reason = "empty name" if str(e) == "empty name" else "name too long"
        if reason is None and not rtype:
            rtype = "student"
        if reason is None and rtype not in ("student", "staff"):
            reason = "invalid type"
        if reason is None and rid in seen:
            reason = "duplicate id"
        if reason is not None:
            _skip(lineno, reason)
            skipped += 1
            continue
        add_reader(db, rid, name, rtype)
        seen.add(rid)
        imported += 1
    return [f"Imported {imported} readers, skipped {skipped}"]


def import_books(db: dict, path: Path) -> list[str]:
    db.setdefault("books", [])
    imported = skipped = 0
    seen = {b["id"] for b in db["books"]}
    for lineno, row in _read_rows(path, ("id", "title", "author", "copies")):
        if not row:
            continue
        if len(row) not in (3, 4):
            _skip(lineno, "wrong number of fields")
            skipped += 1
            continue
        cells = [c.strip() for c in row]
        while len(cells) < 4:
            cells.append("")
        bid, title, author, copies = cells
        reason = None
        try:
            store.parse_id(bid)
        except store.LibError:
            reason = "invalid id"
        if reason is None:
            try:
                title = store.validate_text(title, "title")
            except store.LibError as e:
                reason = "empty title" if str(e) == "empty title" else "title too long"
        if reason is None and copies:
            try:
                n = int(copies)
            except ValueError:
                reason = "invalid copies"
        if reason is None and copies and not 1 <= n <= 20:
            reason = "invalid copies"
        if reason is None:
            n = n if copies else 1
        if reason is None and bid in seen:
            reason = "duplicate id"
        if reason is not None:
            _skip(lineno, reason)
            skipped += 1
            continue
        add_book(db, bid, title, author, n)
        seen.add(bid)
        imported += 1
    return [f"Imported {imported} books, skipped {skipped}"]


def export_loans(db: dict, path: Path) -> list[str]:
    loans = sorted(db.get("loans", []), key=lambda l: (l["reader"], l["book"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["reader", "book", "borrowed", "due", "renewals"])
        for loan in loans:
            writer.writerow([loan["reader"], loan["book"], loan["borrowed"], loan["due"], loan["renewals"]])
    n = len(loans)
    return [f"Exported {n} loan{'s' if n != 1 else ''}"]
