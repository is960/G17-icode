"""history：历史与统计切片 FR-010~FR-013。"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from . import store
from .errors import NotFoundError, ValidationError

_DECK_RE = re.compile(r'^[a-z][a-z0-9-]{1,15}$')
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _deck_format(deck: str) -> None:
    if not _DECK_RE.fullmatch(deck):
        raise ValidationError(f'invalid deck {deck}')


def _check_deck(db: dict, deck: str) -> None:
    _deck_format(deck)
    store.find_deck(db, deck)


def _parse_date(value: str) -> date:
    if not _DATE_RE.fullmatch(value):
        raise ValidationError(f'invalid date {value}')
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(f'invalid date {value}')


def _check_range(date_from: str, date_to: str) -> None:
    if date_from > date_to:
        raise ValidationError('invalid range')


def review_history(db: dict, deck: str, date_from: str | None, date_to: str | None) -> list[str]:
    _deck_format(deck)
    if date_from is not None:
        _parse_date(date_from)
    if date_to is not None:
        _parse_date(date_to)
    if store.find_deck(db, deck) is None:
        raise NotFoundError(f'deck {deck} not found')
    if date_from is not None and date_to is not None:
        _check_range(date_from, date_to)
    lines = []
    for log in sorted(db.get('logs', []), key=lambda l: l['id']):
        if log['deck'] != deck:
            continue
        if date_from is not None and log['date'] < date_from:
            continue
        if date_to is not None and log['date'] > date_to:
            continue
        lines.append(
            f"#{log['id']}  card #{log['card']}  {log['date']}  {log['grade']}"
            f"  box {log['box_before']} -> {log['box_after']}"
        )
    return lines or ['No reviews']


def due_cards(db: dict, deck: str, date: str) -> list[str]:
    _deck_format(deck)
    _parse_date(date)
    if store.find_deck(db, deck) is None:
        raise NotFoundError(f'deck {deck} not found')
    cards = [
        c for c in db.get('cards', [])
        if c['deck'] == deck and c['box'] >= 1 and not c['suspended']
        and c['due_date'] and c['due_date'] <= date
    ]
    cards.sort(key=lambda c: (c['due_date'], c['id']))
    if not cards:
        return ['No due cards']
    lines = [f"#{c['id']}  {c['due_date']}  box {c['box']}" for c in cards]
    n = len(cards)
    lines.append(f'Due {n} card' if n == 1 else f'Due {n} cards')
    return lines


def stats(db: dict, deck: str, date_from: str, date_to: str) -> list[str]:
    _deck_format(deck)
    _parse_date(date_from)
    _parse_date(date_to)
    if store.find_deck(db, deck) is None:
        raise NotFoundError(f'deck {deck} not found')
    _check_range(date_from, date_to)
    logs = [
        l for l in db.get('logs', [])
        if l['deck'] == deck and date_from <= l['date'] <= date_to
    ]
    if not logs:
        return ['No reviews']
    reviews = len(logs)
    new = sum(1 for l in logs if l['box_before'] == 0)
    kept = sum(1 for l in logs if l['grade'] in ('good', 'easy'))
    lapses = sum(1 for l in logs if l['grade'] == 'again')
    retention = (Decimal(kept) * 100 / Decimal(reviews)).quantize(
        Decimal('0.1'), rounding=ROUND_HALF_UP)
    return [
        f'Reviews  {reviews}',
        f'New  {new}',
        f'Retention  {retention}%',
        f'Lapses  {lapses}',
    ]


def forecast(db: dict, deck: str, date: str, days: int) -> list[str]:
    _deck_format(deck)
    start = _parse_date(date)
    if store.find_deck(db, deck) is None:
        raise NotFoundError(f'deck {deck} not found')
    end = (start + timedelta(days=days)).isoformat()
    counts: dict[str, int] = {}
    for c in db.get('cards', []):
        if (c['deck'] == deck and c['box'] >= 1 and not c['suspended']
                and c['due_date'] and date <= c['due_date'] <= end):
            counts[c['due_date']] = counts.get(c['due_date'], 0) + 1
    lines = [f'{d}  {counts[d]}' for d in sorted(counts)]
    return lines or ['No upcoming reviews']
