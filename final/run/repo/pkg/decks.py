"""decks：牌组与卡片功能切片 FR-001~FR-005。"""
from __future__ import annotations

import re

from . import store
from .errors import BusinessError, NotFoundError, ValidationError

_DECK_RE = re.compile(r"^[a-z][a-z0-9-]{1,15}$")
_DIGITS_RE = re.compile(r"^[0-9]+$")


def _validate_deck(deck: str) -> None:
    if not isinstance(deck, str) or not _DECK_RE.match(deck):
        raise ValidationError(f"invalid deck {deck}")


def _validate_limit(value) -> int:
    if isinstance(value, str):
        if not _DIGITS_RE.match(value):
            raise ValidationError(f"invalid limit {value}")
        n = int(value)
    else:
        n = int(value)
    if n < 0 or n > 999:
        raise ValidationError(f"invalid limit {value}")
    return n


def _find_deck(db: dict, deck: str):
    for d in db.get("decks", []):
        if d["id"] == deck:
            return d
    return None


def _require_deck(db: dict, deck: str) -> dict:
    d = _find_deck(db, deck)
    if d is None:
        raise NotFoundError(f"deck {deck} not found")
    return d


def add_deck(db: dict, deck: str, name: str, new_limit: int, review_limit: int) -> None:
    _validate_deck(deck)
    name = name.strip()
    if not name:
        raise ValidationError("empty text")
    nl = _validate_limit(new_limit)
    rl = _validate_limit(review_limit)
    if _find_deck(db, deck) is not None:
        raise BusinessError(f"deck {deck} already exists")
    db.setdefault("decks", []).append(
        {"id": deck, "name": name, "new_limit": nl, "review_limit": rl}
    )
    return f"Deck {deck} added"


def list_decks(db: dict) -> list[str]:
    decks = db.get("decks", [])
    if not decks:
        return ["No decks"]
    cards = db.get("cards", [])
    lines = []
    for d in sorted(decks, key=lambda x: x["id"]):
        total = sum(1 for c in cards if c["deck"] == d["id"])
        lines.append(
            f"{d['id']}  {d['name']}  {d['new_limit']}  {d['review_limit']}  {total}"
        )
    return lines


def set_limits(db: dict, deck: str, new_limit: int, review_limit: int) -> None:
    _validate_deck(deck)
    nl = _validate_limit(new_limit)
    rl = _validate_limit(review_limit)
    d = _require_deck(db, deck)
    d["new_limit"] = nl
    d["review_limit"] = rl
    return f"Deck {deck} updated"


def add_card(db: dict, deck: str, front: str, back: str) -> str:
    _validate_deck(deck)
    front = front.strip()
    back = back.strip()
    if not front or not back:
        raise ValidationError("empty text")
    _require_deck(db, deck)
    card_id = store.next_card_id(db)
    db.setdefault("cards", []).append(
        {
            "id": card_id,
            "deck": deck,
            "front": front,
            "back": back,
            "box": 0,
            "reps": 0,
            "lapses": 0,
            "due_date": None,
            "suspended": False,
        }
    )
    return f"Added card #{card_id}"


def _status(card: dict) -> str:
    if card["suspended"]:
        return "suspended"
    if card["box"] == 0:
        return "new"
    return "learning"


def list_cards(db: dict, deck: str) -> list[str]:
    _validate_deck(deck)
    _require_deck(db, deck)
    cards = sorted(
        (c for c in db.get("cards", []) if c["deck"] == deck), key=lambda c: c["id"]
    )
    if not cards:
        return ["No cards"]
    lines = []
    for c in cards:
        due = c["due_date"] if c["due_date"] else "-"
        lines.append(
            f"#{c['id']}  {_status(c)}  box {c['box']}  due {due}  "
            f"reps {c['reps']}  lapses {c['lapses']}"
        )
    return lines
