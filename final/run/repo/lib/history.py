"""history：评分日志、到期列表、统计与到期预测（FR-010 ~ FR-013）。"""
from __future__ import annotations

from datetime import date as _date
from datetime import timedelta
from decimal import ROUND_HALF_UP
from decimal import Decimal

from . import errors


def _check_deck(db: dict, deck: str) -> None:
    decks = db.setdefault("decks", [])
    if not any(d.get("id") == deck for d in decks):
        raise errors.NotFoundError(f"deck {deck} not found")


def _in_range(value: str, from_date: str | None, to_date: str | None) -> bool:
    if from_date is not None and value < from_date:
        return False
    if to_date is not None and value > to_date:
        return False
    return True


def _check_range(from_date: str | None, to_date: str | None) -> None:
    if from_date is not None and to_date is not None and from_date > to_date:
        raise errors.ParamError("invalid range")


def history(db: dict, deck: str, from_date: str | None, to_date: str | None) -> list[str]:
    deck = errors.validate(deck, "deck")
    if from_date is not None:
        from_date = errors.validate(from_date, "date")
    if to_date is not None:
        to_date = errors.validate(to_date, "date")
    _check_deck(db, deck)
    _check_range(from_date, to_date)
    logs = sorted(db.setdefault("logs", []), key=lambda l: l["seq"])
    rows = [
        f"#{l['seq']}  card #{l['card']}  {l['date']}  {l['grade']}  "
        f"box {l['box_before']} -> {l['box_after']}"
        for l in logs
        if l["deck"] == deck and _in_range(l["date"], from_date, to_date)
    ]
    return rows or ["No reviews"]


def due(db: dict, deck: str, date: str) -> list[str]:
    deck = errors.validate(deck, "deck")
    date = errors.validate(date, "date")
    _check_deck(db, deck)
    cards = [
        c for c in db.setdefault("cards", [])
        if c["deck"] == deck and c["box"] >= 1 and not c["suspended"]
        and c["due_date"] is not None and c["due_date"] <= date
    ]
    cards.sort(key=lambda c: (c["due_date"], c["id"]))
    if not cards:
        return ["No due cards"]
    rows = [f"#{c['id']}  {c['due_date']}  box {c['box']}" for c in cards]
    n = len(cards)
    rows.append(f"Due {n} card" if n == 1 else f"Due {n} cards")
    return rows


def stats(db: dict, deck: str, from_date: str, to_date: str) -> list[str]:
    deck = errors.validate(deck, "deck")
    from_date = errors.validate(from_date, "date")
    to_date = errors.validate(to_date, "date")
    _check_deck(db, deck)
    _check_range(from_date, to_date)
    logs = [
        l for l in db.setdefault("logs", [])
        if l["deck"] == deck and _in_range(l["date"], from_date, to_date)
    ]
    if not logs:
        return ["No reviews"]
    reviews = len(logs)
    new = sum(1 for l in logs if l["box_before"] == 0)
    kept = sum(1 for l in logs if l["grade"] in ("good", "easy"))
    lapses = sum(1 for l in logs if l["grade"] == "again")
    pct = (Decimal(kept) * 100 / Decimal(reviews)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )
    return [
        f"Reviews  {reviews}",
        f"New  {new}",
        f"Retention  {pct}%",
        f"Lapses  {lapses}",
    ]


def forecast(db: dict, deck: str, date: str, days: int) -> list[str]:
    deck = errors.validate(deck, "deck")
    date = errors.validate(date, "date")
    _check_deck(db, deck)
    start = _date.fromisoformat(date)
    end = start + timedelta(days=days)
    counts: dict[str, int] = {}
    for c in db.setdefault("cards", []):
        if c["deck"] != deck or c["box"] < 1 or c["suspended"] or c["due_date"] is None:
            continue
        if start <= _date.fromisoformat(c["due_date"]) <= end:
            counts[c["due_date"]] = counts.get(c["due_date"], 0) + 1
    if not counts:
        return ["No upcoming reviews"]
    return [f"{d}  {counts[d]}" for d in sorted(counts)]
