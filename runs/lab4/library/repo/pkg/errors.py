"""errors：三类错误异常与退出码映射。"""
from __future__ import annotations


class UsageError(Exception):
    exit_code = 2


class NotFoundError(Exception):
    exit_code = 3


class BusinessError(Exception):
    exit_code = 4


def to_exit_code(exc: Exception) -> int:
    return getattr(exc, "exit_code", 1)
