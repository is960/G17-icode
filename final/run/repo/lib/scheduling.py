"""scheduling：复习队列、评分与暂停/恢复（FR-006 ~ FR-009）。"""
from __future__ import annotations

import datetime

from . import store
from .errors import BusinessError, NotFoundError

_INTERVALS = {1: 1, 2: 2, 3: 4, 4: 7, 5: 15}


def _deck(db, name):
    for d in db.setdefault("decks", []):
        if d["id"] == name:
            return d
    return None


def _find_card(db, card_id):
    for c in db.setdefault("cards", []):
        if c["id"] == card_id:
            return c
    return None


def _pick(db, deck, date):
    deck_obj = _deck(db, deck)
    logs = db.setdefault("logs", [])
    day = [l for l in logs if l["deck"] == deck and l["date"] == date]
    review_left = max(0, deck_obj["review_limit"] - sum(1 for l in day if l["box_before"] >= 1))
    new_left = max(0, deck_obj["new_limit"] - sum(1 for l in day if l["box_before"] == 0))
    cards = db.setdefault("cards", [])
    review = sorted(
        (c for c in cards if c["deck"] == deck and c["box"] >= 1
         and not c["suspended"] and c["due_date"] is not None and c["due_date"] <= date),
        key=lambda c: (c["due_date"], c["id"]),
    )[:review_left]
    new = sorted(
        (c for c in cards if c["deck"] == deck and c["box"] == 0 and not c["suspended"]),
        key=lambda c: c["id"],
    )[:new_left]
    return review, new


def review_queue(db: dict, deck: str, date: str) -> list[str]:
    if _deck(db, deck) is None:
        raise NotFoundError(f"deck {deck} not found")
    review, new = _pick(db, deck, date)
    if not review and not new:
        return ["No cards to review"]
    lines = [f"Review {len(review)}"]
    lines += [f"#{c['id']}  {c['front']}" for c in review]
    lines.append(f"New {len(new)}")
    lines += [f"#{c['id']}  {c['front']}" for c in new]
    return lines


def grade(db: dict, card_id: int, grade: str, date: str) -> None:
    card = _find_card(db, card_id)
    if card is None:
        raise NotFoundError(f"card #{card_id} not found")
    if card["suspended"]:
        raise BusinessError(f"card #{card_id} is suspended")
    if card["box"] >= 1 and card["due_date"] > date:
        raise BusinessError(f"card #{card_id} is not due")
    review, new = _pick(db, card["deck"], date)
    if card not in review and card not in new:
        raise BusinessError(f"card #{card_id} is not in today's queue")
    box_before = card["box"]
    if grade == "again":
        card["box"] = 1
        card["lapses"] += 1
    elif grade == "good":
        card["box"] = min(card["box"] + 1, 5)
    else:
        card["box"] = min(card["box"] + 2, 5)
    card["reps"] += 1
    due = (datetime.date.fromisoformat(date)
           + datetime.timedelta(days=_INTERVALS[card["box"]])).isoformat()
    card["due_date"] = due
    logs = db.setdefault("logs", [])
    logs.append({
        "seq": store.next_log_id(db),
        "deck": card["deck"],
        "card": card["id"],
        "date": date,
        "grade": grade,
        "box_before": box_before,
        "box_after": card["box"],
    })
    print(f"Graded #{card['id']}  {grade}  box {card['box']}  due {due}")
    if card["lapses"] >= 4:
        card["suspended"] = True
        print(f"Suspended #{card['id']} (leech)")


def suspend(db: dict, card_id: int) -> None:
    card = _find_card(db, card_id)
    if card is None:
        raise NotFoundError(f"card #{card_id} not found")
    if card["suspended"]:
        raise BusinessError(f"card #{card_id} already suspended")
    card["suspended"] = True
    print(f"Suspended #{card['id']}")


def resume(db: dict, card_id: int, date: str) -> None:
    card = _find_card(db, card_id)
    if card is None:
        raise NotFoundError(f"card #{card_id} not found")
    if not card["suspended"]:
        raise BusinessError(f"card #{card_id} is not suspended")
    card["suspended"] = False
    card["box"] = 1
    card["lapses"] = 0
    card["due_date"] = date
    print(f"Resumed #{card['id']}")
