"""store：数据库读写、错误类型与格式校验/格式化辅助。"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path


class ValidationError(Exception):
    exit_code = 2


class NotFoundError(Exception):
    exit_code = 3


class RuleError(Exception):
    exit_code = 4


def load_db(path: Path) -> dict:
    db: dict = {}
    if Path(path).exists():
        db = json.loads(Path(path).read_text(encoding="utf-8"))
    db.setdefault("employees", {})
    db.setdefault("projects", {})
    db.setdefault("entries", [])
    db.setdefault("next_id", 1)
    return db


def save_db(db: dict, path: Path) -> None:
    Path(path).write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError(f"invalid date {value}")


def parse_time(value: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{2}):(\d{2})", value)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValidationError(f"invalid time {value}")
    return int(m.group(1)), int(m.group(2))


def check_employee_id(value: str) -> None:
    if not re.fullmatch(r"E[0-9]{3}", value):
        raise ValidationError(f"invalid id {value}")


def check_project_code(value: str) -> None:
    if not re.fullmatch(r"[A-Z]{3,6}", value):
        raise ValidationError(f"invalid project code {value}")


def round_duration(minutes: int) -> int:
    rem = minutes % 15
    if rem >= 8:
        minutes += 15 - rem
    else:
        minutes -= rem
    return minutes


def fmt_duration(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"
