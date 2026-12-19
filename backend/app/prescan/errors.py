from __future__ import annotations

from typing import Any


class PrescanError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, field: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.field = field

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.field:
            body["field"] = self.field
        return body


def input_error(field: str, message: str) -> PrescanError:
    return PrescanError("ERR-16", message, 400, field)


def token_error() -> PrescanError:
    return PrescanError("ERR-17", "査定の有効期限が切れました。もう一度査定してください", 403)
