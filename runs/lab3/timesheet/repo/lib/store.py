"""store：数据文件读写、错误类型、时长取整/格式化与日期时间校验等共享工具。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

DATA_FILE = "ts_data.json"


class AppError(Exception):
    """所有业务错误：message 为已含 error: 前缀的文本，exit_code 为退出码。"""

    def __init__(self, message: str, exit_code: int):
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code


def load(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        return {"employees": {}, "projects": {}, "entries": []}
    db = json.loads(p.read_text(encoding="utf-8"))
    db.setdefault("employees", {})
    db.setdefault("projects", {})
    db.setdefault("entries", [])
    return db


def save(db: dict, path: str) -> None:
    Path(path).write_text(
        json.dumps(db, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def parse_date(value: str) -> datetime:
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise AppError(f"error: invalid date {value}", 2) from None


def parse_time(value: str) -> datetime:
    try:
        return datetime.strptime(value, "%H:%M")
    except ValueError:
        raise AppError(f"error: invalid time {value}", 2) from None


def round_minutes(raw: int) -> int:
    return (raw + 7) // 15 * 15


def format_duration(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"
