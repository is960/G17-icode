"""impexp：CSV 导入读者/书、导出借阅（FR-021~FR-023）。"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

from . import catalog, errors, readers, store


def _read_rows(path: str, expected: list[str]) -> list[tuple[int, list[str]]]:
    p = Path(path)
    if not p.exists():
        raise errors.NotFoundError(f"file not found: {path}")
    with p.open(encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    if not rows or rows[0] != expected:
        raise errors.UsageError("bad header")
    return list(enumerate(rows[1:], start=2))


def import_readers(db: dict, path: str) -> list[str]:
    db.setdefault("readers", {})
    skipped = 0
    seen: set[str] = set()
    for n, row in _read_rows(path, ["id", "name", "type"]):
        if not row:
            continue
        reason = None
        if len(row) != 3:
            reason = "wrong number of fields"
        else:
            raw_id, raw_name, raw_type = row
            try:
                rid = store.parse_id(raw_id)
            except errors.UsageError:
                reason = "invalid id"
            if reason is None:
                try:
                    name = store.clean_text(raw_name, "name")
                except errors.UsageError as exc:
                    reason = "empty name" if str(exc) == "empty name" else "name too long"
            if reason is None:
                rtype = raw_type.strip() or "student"
                if rtype not in ("student", "staff"):
                    reason = "invalid type"
            if reason is None and (rid in db["readers"] or rid in seen):
                reason = "duplicate id"
        if reason is not None:
            skipped += 1
            print(f"line {n}: {reason}", file=sys.stderr)
            continue
        seen.add(rid)
        readers.add_reader(db, rid, name, rtype)
    return [f"Imported {len(seen)} readers, skipped {skipped}"]


def import_books(db: dict, path: str) -> list[str]:
    db.setdefault("books", {})
    skipped = 0
    seen: set[str] = set()
    for n, row in _read_rows(path, ["id", "title", "author", "copies"]):
        if not row:
            continue
        reason = None
        if len(row) != 4:
            reason = "wrong number of fields"
        else:
            raw_id, raw_title, raw_author, raw_copies = row
            try:
                bid = store.parse_id(raw_id)
            except errors.UsageError:
                reason = "invalid id"
            if reason is None:
                try:
                    title = store.clean_text(raw_title, "title")
                except errors.UsageError as exc:
                    reason = "empty title" if str(exc) == "empty title" else "title too long"
            if reason is None:
                raw_copies = raw_copies.strip() or "1"
                try:
                    copies = catalog._parse_copies(raw_copies)
                except errors.UsageError:
                    reason = "invalid copies"
            if reason is None and (bid in db["books"] or bid in seen):
                reason = "duplicate id"
        if reason is not None:
            skipped += 1
            print(f"line {n}: {reason}", file=sys.stderr)
            continue
        seen.add(bid)
        author = raw_author.strip() or None
        catalog.add_book(db, bid, title, author, copies)
    return [f"Imported {len(seen)} books, skipped {skipped}"]


def export_loans(db: dict, path: str) -> list[str]:
    loans = sorted(db.get("loans", []), key=lambda l: (l["reader"], l["book"]))
    with Path(path).open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["reader", "book", "borrowed", "due", "renewals"])
        for l in loans:
            w.writerow([l["reader"], l["book"], l["borrowed"], l["due"], l["renewals"]])
    n = len(loans)
    word = "loan" if n == 1 else "loans"
    return [f"Exported {n} {word}"]
