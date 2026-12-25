"""errors：带退出码的错误类型。"""
from __future__ import annotations


class MemoError(Exception):
    code = 1

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        self.exit_code = self.code


class ValidationError(MemoError):
    code = 2


class NotFoundError(MemoError):
    code = 3


class BusinessError(MemoError):
    code = 4
