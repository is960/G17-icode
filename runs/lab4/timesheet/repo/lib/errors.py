"""ts 模块：异常（带退出码）与参数校验。"""
from __future__ import annotations

import re
from datetime import date

_ID_RE = re.compile(r'^E\d{3}$')
_PROJECT_RE = re.compile(r'^[A-Z]{3,6}$')


class TsError(Exception):
    exit_code = 1


class ValidationError(TsError):
    exit_code = 2


class NotFoundError(TsError):
    exit_code = 3


class BusinessError(TsError):
    exit_code = 4


def parse_date(value: str) -> date:
    m = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})', value)
    if not m:
        raise ValidationError(f'invalid date {value}')
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return date(y, mo, d)
    except ValueError:
        raise ValidationError(f'invalid date {value}')


def parse_time(value: str) -> tuple[int, int]:
    m = re.fullmatch(r'(\d{2}):(\d{2})', value)
    if not m:
        raise ValidationError(f'invalid time {value}')
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        raise ValidationError(f'invalid time {value}')
    return h, mi


def check_id(value: str) -> str:
    if not _ID_RE.fullmatch(value):
        raise ValidationError(f'invalid id {value}')
    return value


def check_project_code(value: str) -> str:
    if not _PROJECT_RE.fullmatch(value):
        raise ValidationError(f'invalid project code {value}')
    return value
