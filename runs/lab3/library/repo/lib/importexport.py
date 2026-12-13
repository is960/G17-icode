"""importexport：从 CSV 导入读者与书、导出借阅（FR-021~FR-023）。"""
from __future__ import annotations

import sys
from pathlib import Path

from . import readers, catalog
from .errors import UsageError, NotFoundError, validate_id


def _read_lines(path: Path) -> list[str]:
    if not path.exists():
        raise NotFoundError(f"file not found: {path}")
    return path.read_text(encoding="utf-8").splitlines()


def _skip(line_no: int, reason: str) -> None:
    print(f"line {line_no}: {reason}", file=sys.stderr)


def import_readers(db: dict, path: Path) -> list[str]:
    path = Path(path)
    lines = _read_lines(path)
    if not lines or lines[0] != "id,name,type":
        raise UsageError("bad header")
    seen = {r["id"] for r in db.get("readers", [])}
    imported = skipped = 0
    for i, line in enumerate(lines[1:], start=2):
        if line == "":
            continue
        fields = line.split(",")
        reason = None
        rid = name = rtype = ""
        if len(fields) != 3:
            reason = "wrong number of fields"
        else:
            rid, name, rtype = fields
            try:
                rid = validate_id(rid)
            except UsageError:
                reason = "invalid id"
            else:
                name = name.strip()
                if name == "":
                    reason = "empty name"
                elif len(name) > 40:
                    reason = "name too long"
                else:
                    rtype = rtype.strip()
                    if rtype not in ("", "student", "staff"):
                        reason = "invalid type"
                    elif rid in seen:
                        reason = "duplicate id"
        if reason is not None:
            _skip(i, reason)
            skipped += 1
        else:
            if rtype == "":
                rtype = "student"
            readers.add_reader(db, rid, name, rtype)
            seen.add(rid)
            imported += 1
    return [f"Imported {imported} readers, skipped {skipped}"]


def _parse_copies(value: str):
    value = value.strip()
    if value == "":
        return 1
    if not value.isdigit():
        return None
    n = int(value)
    return n if n >= 1 else None


def import_books(db: dict, path: Path) -> list[str]:
    path = Path(path)
    lines = _read_lines(path)
    if not lines or lines[0] != "id,title,author,copies":
        raise UsageError("bad header")
    seen = {b["id"] for b in db.get("books", [])}
    imported = skipped = 0
    for i, line in enumerate(lines[1:], start=2):
        if line == "":
            continue
        fields = line.split(",")
        reason = None
        bid = title = author = copies = ""
        if len(fields) != 4:
            reason = "wrong number of fields"
        else:
            bid, title, author, copies = fields
            try:
                bid = validate_id(bid)
            except UsageError:
                reason = "invalid id"
            else:
                title = title.strip()
                if title == "":
                    reason = "empty title"
                elif len(title) > 40:
                    reason = "title too long"
                else:
                    n = _parse_copies(copies)
                    if n is None:
                        reason = "invalid copies"
                    elif bid in seen:
                        reason = "duplicate id"
        if reason is not None:
            _skip(i, reason)
            skipped += 1
        else:
            author = author.strip()
            catalog.add_book(db, bid, title, author if author else None, n)
            seen.add(bid)
            imported += 1
    return [f"Imported {imported} books, skipped {skipped}"]


def export_loans(db: dict, path: Path) -> list[str]:
    path = Path(path)
    loans = sorted((l for l in db.get("loans", []) if "returned" not in l),
                   key=lambda l: (l["reader"], l["book"]))
    rows = ["reader,book,borrowed,due,renewals"]
    for l in loans:
        rows.append(f"{l['reader']},{l['book']},{l['borrowed']},{l['due']},{l['renewals']}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    n = len(loans)
    return [f"Exported {n} {'loan' if n == 1 else 'loans'}"]
