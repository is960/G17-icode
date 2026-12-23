"""decks：牌组与卡片的新建、改限额与列表（FR-001 ~ FR-005）。"""
from __future__ import annotations

from .errors import BusinessError, NotFoundError, validate
from .store import next_card_id


def _find_deck(db: dict, deck: str) -> dict:
    for d in db.get('decks', []):
        if d['id'] == deck:
            return d
    raise NotFoundError(f'deck {deck} not found')


def add_deck(db: dict, deck: str, name: str, new_limit: int, review_limit: int) -> None:
    deck = validate(deck, 'deck')
    name = validate(name, 'text')
    decks = db.setdefault('decks', [])
    if any(d['id'] == deck for d in decks):
        raise BusinessError(f'deck {deck} already exists')
    decks.append({'id': deck, 'name': name,
                  'new_limit': new_limit, 'review_limit': review_limit})


def set_limits(db: dict, deck: str, new_limit: int, review_limit: int) -> None:
    deck = validate(deck, 'deck')
    d = _find_deck(db, deck)
    d['new_limit'] = new_limit
    d['review_limit'] = review_limit


def list_decks(db: dict) -> list[str]:
    decks = db.get('decks', [])
    if not decks:
        return ['No decks']
    cards = db.get('cards', [])
    rows = []
    for d in sorted(decks, key=lambda d: d['id']):
        count = sum(1 for c in cards if c['deck'] == d['id'])
        rows.append(f"{d['id']}  {d['name']}  {d['new_limit']}  {d['review_limit']}  {count}")
    return rows


def add_card(db: dict, deck: str, front: str, back: str) -> int:
    deck = validate(deck, 'deck')
    front = validate(front, 'text')
    back = validate(back, 'text')
    _find_deck(db, deck)
    cid = next_card_id(db)
    db.setdefault('cards', []).append({
        'id': cid, 'deck': deck, 'front': front, 'back': back,
        'box': 0, 'reps': 0, 'lapses': 0, 'due_date': None, 'suspended': False,
    })
    return cid


def list_cards(db: dict, deck: str) -> list[str]:
    deck = validate(deck, 'deck')
    _find_deck(db, deck)
    cards = [c for c in db.get('cards', []) if c['deck'] == deck]
    if not cards:
        return ['No cards']
    rows = []
    for c in sorted(cards, key=lambda c: c['id']):
        if c['suspended']:
            status = 'suspended'
        elif c['box'] == 0:
            status = 'new'
        else:
            status = 'learning'
        due = c['due_date'] or '-'
        rows.append(f"#{c['id']}  {status}  box {c['box']}  due {due}  "
                    f"reps {c['reps']}  lapses {c['lapses']}")
    return rows
