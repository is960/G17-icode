"""store：数据文件读写、记录编号分配、15 分钟取整与时长格式化（R-005/R-006）。"""
from __future__ import annotations

import json
from pathlib import Path

DEFAULT = {"employees": {}, "projects": {}, "entries": [], "next_id": 1}


def load(path: str) -> dict:
    p = Path(path)
    if not p.exists():
        return {k: (v.copy() if isinstance(v, (dict, list)) else v) for k, v in DEFAULT.items()}
    with p.open(encoding="utf-8") as f:
        db = json.load(f)
    for key, value in DEFAULT.items():
        if key not in db:
            db[key] = (value.copy() if isinstance(value, (dict, list)) else value)
    return db


def save(path: str, db: dict) -> None:
    with Path(path).open("w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def next_id(db: dict) -> int:
    rid = db.setdefault("next_id", 1)
    db["next_id"] = rid + 1
    return rid


def round_minutes(minutes: int) -> int:
    return (minutes + 7) // 15 * 15


def fmt_hours(total_minutes: int) -> str:
    h, m = divmod(total_minutes, 60)
    return f"{h}:{m:02d}"
