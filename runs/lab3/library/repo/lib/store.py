"""load and save the single JSON data file; initialize an empty database."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path


def _dec_to_str(o):
    if isinstance(o, Decimal):
        return str(o)
    return o


def load(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        db = json.load(f)
    for entries in db.get("fines", {}).values():
        for e in entries:
            if isinstance(e.get("amount"), str):
                e["amount"] = Decimal(e["amount"])
            if isinstance(e.get("paid"), str):
                e["paid"] = Decimal(e["paid"])
    return db


def save(db: dict, path: Path) -> None:
    with Path(path).open("w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, default=_dec_to_str)
