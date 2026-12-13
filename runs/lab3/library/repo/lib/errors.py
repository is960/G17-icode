"""errors：三类异常与参数格式校验（日期、编号、文本、金额）。"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal


class UsageError(Exception):
    exit_code = 2


class NotFoundError(Exception):
    exit_code = 3


class BusinessError(Exception):
    exit_code = 4


_ID_RE = re.compile(r'^[A-Z][0-9]{3}$')
_DATE_RE = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')
_AMOUNT_RE = re.compile(r'^(0|[1-9][0-9]*)(\.[0-9]{1,2})?$')


def validate_date(value: str) -> date:
    if not _DATE_RE.match(value):
        raise UsageError(f'invalid date {value}')
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise UsageError(f'invalid date {value}')


def validate_id(value: str, letter: str | None = None) -> str:
    if not _ID_RE.match(value) or (letter is not None and value[0] != letter):
        raise UsageError(f'invalid id {value}')
    return value


def validate_amount(value: str) -> Decimal:
    if not _AMOUNT_RE.match(value):
        raise UsageError(f'invalid amount {value}')
    return Decimal(value)


def clean_text(value: str, field: str) -> str:
    text = value.strip()
    if not text:
        raise UsageError(f'empty {field}')
    if len(text) > 40:
        raise UsageError(f'{field} too long')
    return text
