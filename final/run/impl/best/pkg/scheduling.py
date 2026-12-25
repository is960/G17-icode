"""scheduling：复习调度切片 FR-006~FR-009。"""
from __future__ import annotations

import re
from datetime import date, timedelta

from .errors import BusinessError, NotFoundError, ValidationError
from .store import next_log_id

DECK_RE = re.compile(r"^[a-z][a-z0-9-]{1,15}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
INTERVALS = (0, 1, 2, 4, 7, 15)
GRADES = ("again", "good", "easy")


def _check_deck(deck: str) -> None:
    if not DECK_RE.fullmatch(deck):
        raise ValidationError(f"invalid deck {deck}")


def _parse_date(value: str) -> date:
    if not DATE_RE.fullmatch(value):
        raise ValidationError(f"invalid date {value}")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(f"invalid date {value}")


def _check_grade(grade: str) -> None:
    if grade not in GRADES:
        raise ValidationError(f"invalid grade {grade}")


def _find_deck(db: dict, deck: str) -> dict:
    for d in db.setdefault("decks", []):
        if d["id"] == deck:
            return d
    raise NotFoundError(f"deck {deck} not found")


def _find_card(db: dict, card_id: int) -> dict:
    for c in db.setdefault("cards", []):
        if c["id"] == card_id:
            return c
    raise NotFoundError(f"card #{card_id} not found")


def build_queue(db: dict, deck: str, date: str) -> list[dict]:
    _check_deck(deck)
    _parse_date(date)
    d = _find_deck(db, deck)
    logs = db.setdefault("logs", [])
    new_used = sum(1 for l in logs if l["deck"] == deck and l["date"] == date and l["box_before"] == 0)
    review_used = sum(1 for l in logs if l["deck"] == deck and l["date"] == date and l["box_before"] >= 1)
    new_left = max(0, d["new_limit"] - new_used)
    review_left = max(0, d["review_limit"] - review_used)
    cards = db.setdefault("cards", [])
    review_sel = sorted(
        (c for c in cards
         if c["deck"] == deck and c["box"] >= 1 and not c["suspended"]
         and c["due_date"] is not None and c["due_date"] <= date),
        key=lambda c: (c["due_date"], c["id"]),
    )[:review_left]
    new_sel = sorted(
        (c for c in cards if c["deck"] == deck and c["box"] == 0 and not c["suspended"]),
        key=lambda c: c["id"],
    )[:new_left]
    return review_sel + new_sel


def review_queue(db: dict, deck: str, date: str) -> list[str]:
    queue = build_queue(db, deck, date)
    if not queue:
        return ["No cards to review"]
    review_sel = [c for c in queue if c["box"] >= 1]
    new_sel = [c for c in queue if c["box"] == 0]
    lines = [f"Review {len(review_sel)}"]
    lines += [f"#{c['id']}  {c['front']}" for c in review_sel]
    lines.append(f"New {len(new_sel)}")
    lines += [f"#{c['id']}  {c['front']}" for c in new_sel]
    return lines


def grade_card(db: dict, card_id: int, grade: str, date: str) -> list[str]:
    _check_grade(grade)
    d = _parse_date(date)
    card = _find_card(db, card_id)
    if card["suspended"]:
        raise BusinessError(f"card #{card_id} is suspended")
    if card["box"] >= 1 and card["due_date"] > date:
        raise BusinessError(f"card #{card_id} is not due")
    if not any(c is card for c in build_queue(db, card["deck"], date)):
        raise BusinessError(f"card #{card_id} is not in today's queue")
    box_before = card["box"]
    if grade == "again":
        box_after = 1
        card["lapses"] += 1
    elif grade == "good":
        box_after = min(box_before + 1, 5)
    else:
        box_after = min(box_before + 2, 5)
    card["box"] = box_after
    card["reps"] += 1
    card["due_date"] = (d + timedelta(days=INTERVALS[box_after])).isoformat()
    db.setdefault("logs", []).append({
        "id": next_log_id(db),
        "deck": card["deck"],
        "card": card_id,
        "date": date,
        "grade": grade,
        "box_before": box_before,
        "box_after": box_after,
    })
    lines = [f"Graded #{card_id}  {grade}  box {box_after}  due {card['due_date']}"]
    if card["lapses"] == 4:
        card["suspended"] = True
        lines.append(f"Suspended #{card_id} (leech)")
    return lines


def suspend_card(db: dict, card_id: int) -> None:
    card = _find_card(db, card_id)
    if card["suspended"]:
        raise BusinessError(f"card #{card_id} already suspended")
    card["suspended"] = True


def resume_card(db: dict, card_id: int, date: str) -> None:
    _parse_date(date)
    card = _find_card(db, card_id)
    if not card["suspended"]:
        raise BusinessError(f"card #{card_id} is not suspended")
    card["suspended"] = False
    card["box"] = 1
    card["lapses"] = 0
    card["due_date"] = date
