"""store：数据文件读写、全局校验与错误类型、金额/日期/编号解析与格式化。"""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ID_RE = re.compile(r"^[A-Z][0-9]{3}$")
AMOUNT_RE = re.compile(r"^\d+(\.\d{1,2})?$")


def load(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save(path: Path, db: dict) -> None:
    with Path(path).open("w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


class LibError(Exception):
    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise LibError(f"invalid date {value}", 2)


def parse_id(value: str) -> str:
    if not ID_RE.match(value):
        raise LibError(f"invalid id {value}", 2)
    return value


def parse_amount(value: str) -> Decimal:
    if not AMOUNT_RE.match(value):
        raise LibError(f"invalid amount {value}", 2)
    amount = Decimal(value)
    if amount <= 0:
        raise LibError(f"invalid amount {value}", 2)
    return amount


def fmt_amount(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def validate_text(value: str, field: str) -> str:
    text = value.strip()
    if not text:
        raise LibError(f"empty {field}", 2)
    if len(text) > 40:
        raise LibError(f"{field} too long", 2)
    return text
