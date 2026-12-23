"""errors：异常类型与 R-001 参数/空文本统一校验。"""
from __future__ import annotations

import re
from datetime import date

_DECK_RE = re.compile(r'^[a-z][a-z0-9-]{1,15}$')
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_INT_RE = re.compile(r'^\d+$')
_GRADES = ('again', 'good', 'easy')


class ParamError(Exception):
    exit_code = 2


class NotFoundError(Exception):
    exit_code = 3


class BusinessError(Exception):
    exit_code = 4


def _deck(value: str) -> str:
    if _DECK_RE.match(value):
        return value
    raise ParamError(f'invalid deck {value}')


def _date(value: str) -> str:
    if _DATE_RE.match(value):
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise ParamError(f'invalid date {value}')


def _card(value: str) -> str:
    if _INT_RE.match(value) and int(value) >= 1:
        return str(int(value))
    raise ParamError(f'invalid card {value}')


def _grade(value: str) -> str:
    if value in _GRADES:
        return value
    raise ParamError(f'invalid grade {value}')


def _limit(value: str) -> str:
    if _INT_RE.match(value) and 0 <= int(value) <= 999:
        return str(int(value))
    raise ParamError(f'invalid limit {value}')


def _days(value: str) -> str:
    if _INT_RE.match(value) and 0 <= int(value) <= 999:
        return str(int(value))
    raise ParamError(f'invalid days {value}')


def _text(value: str) -> str:
    text = value.strip()
    if text:
        return text
    raise ParamError('empty text')


_CHECKS = {
    'deck': _deck,
    'date': _date,
    'card': _card,
    'grade': _grade,
    'limit': _limit,
    'days': _days,
    'text': _text,
}


def validate(value: str, kind: str) -> str:
    check = _CHECKS.get(kind)
    if check is None:
        raise ParamError(f'invalid kind {kind}')
    return check(value)
