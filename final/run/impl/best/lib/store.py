"""store：读写 memo.json，分配卡片编号与日志序号。"""
from __future__ import annotations

import json
from pathlib import Path


def _default_db() -> dict:
    return {"decks": [], "cards": [], "logs": []}


def load(path: Path) -> dict:
    db = _default_db()
    if not path.exists():
        return db
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    for key in db:
        if key in data:
            db[key] = data[key]
    return db


def save(path: Path, db: dict) -> None:
    for key in ("decks", "cards", "logs"):
        db.setdefault(key, [])
    with path.open("w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def next_card_id(db: dict) -> int:
    cards = db.setdefault("cards", [])
    return max((c["id"] for c in cards), default=0) + 1


def next_log_id(db: dict) -> int:
    logs = db.setdefault("logs", [])
    return max((log["seq"] for log in logs), default=0) + 1
