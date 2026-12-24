"""store：数据文件读写、参数级校验（日期/编号/金额/文本）、共享副本与罚款计算。"""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .errors import UsageError

_ID_RE = re.compile(r"^[A-Z]\d{3}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_AMOUNT_RE = re.compile(r"^\d+(\.\d{1,2})?$")

_RATES = {"student": Decimal("0.50"), "staff": Decimal("0.20")}
_FINE_CAP = Decimal("20.00")
_CENT = Decimal("0.01")


def load(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        return {"readers": {}, "books": {}, "loans": []}
    with path.open(encoding="utf-8") as f:
        db = json.load(f)
    db.setdefault("readers", {})
    db.setdefault("books", {})
    db.setdefault("loans", [])
    return db


def save(path: Path, db: dict) -> None:
    with Path(path).open("w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def parse_date(value: str) -> date:
    if not _DATE_RE.match(value):
        raise UsageError(f"invalid date {value}")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise UsageError(f"invalid date {value}")


def parse_id(value: str) -> str:
    if not _ID_RE.match(value):
        raise UsageError(f"invalid id {value}")
    return value


def parse_amount(value: str) -> Decimal:
    if not _AMOUNT_RE.match(value) or Decimal(value) <= 0:
        raise UsageError(f"invalid amount {value}")
    return Decimal(value)


def clean_text(value: str, field: str) -> str:
    text = value.strip()
    if not text:
        raise UsageError(f"empty {field}")
    if len(text) > 40:
        raise UsageError(f"{field} too long")
    return text


def available_copies(db: dict, book_id: str) -> int:
    db.setdefault("books", {})
    db.setdefault("loans", [])
    book = db["books"][book_id]
    on_loan = sum(1 for loan in db["loans"] if loan["book"] == book_id)
    held = sum(1 for h in book.get("holds", []) if h["status"] == "ready")
    return book["copies"] - on_loan - held


def unpaid_fines(db: dict, reader_id: str) -> Decimal:
    db.setdefault("readers", {})
    reader = db["readers"].get(reader_id)
    if reader is None:
        return Decimal("0.00")
    total = sum(
        (Decimal(f["amount"]) for f in reader.get("fines", []) if not f.get("paid", False)),
        Decimal("0"),
    )
    return total.quantize(_CENT, rounding=ROUND_HALF_UP)


def _compute_fine(reader_type: str, days: int) -> Decimal:
    fine = (Decimal(days) * _RATES[reader_type]).quantize(_CENT, rounding=ROUND_HALF_UP)
    return min(fine, _FINE_CAP)
