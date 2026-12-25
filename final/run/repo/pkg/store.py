"""store：读写 data.json，提供牌组/卡片/日志的定位与编号分配。"""
from __future__ import annotations

import json
from pathlib import Path


def _fresh() -> dict:
    return {"decks": [], "cards": [], "logs": []}


def load(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        return _fresh()
    with p.open("r", encoding="utf-8") as f:
        db = json.load(f)
    for key in ("decks", "cards", "logs"):
        db.setdefault(key, [])
    return db


def save(db: dict, path: str) -> None:
    p = Path(path)
    if p.parent != Path(""):
        p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def find_deck(db: dict, deck: str) -> dict | None:
    for d in db.setdefault("decks", []):
        if d.get("id") == deck:
            return d
    return None


def find_card(db: dict, card_id: int) -> dict | None:
    for c in db.setdefault("cards", []):
        if c.get("id") == card_id:
            return c
    return None


def next_card_id(db: dict) -> int:
    return max((c.get("id", 0) for c in db.setdefault("cards", [])), default=0) + 1


def next_log_id(db: dict) -> int:
    return max((l.get("id", 0) for l in db.setdefault("logs", [])), default=0) + 1
