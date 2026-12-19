from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .errors import token_error

TOKEN_TTL = timedelta(days=7)
DEFAULT_SECRET_FILE = Path(__file__).resolve().parents[2] / "prescan_secret.key"


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def load_secret(secret_file: Path | None = None) -> bytes:
    env = os.environ.get("PRESCAN_SECRET")
    if env:
        return env.encode("utf-8")
    path = Path(secret_file or DEFAULT_SECRET_FILE)
    if path.is_file():
        return path.read_text(encoding="ascii").strip().encode("ascii")
    value = secrets.token_hex(32)
    path.write_text(value, encoding="ascii")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value.encode("ascii")


class TokenSigner:
    def __init__(self, secret: bytes, ttl: timedelta = TOKEN_TTL):
        if len(secret) < 16:
            raise ValueError("secret too short")
        self._secret = secret
        self.ttl = ttl

    def _sign(self, body: str) -> str:
        return _b64e(hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest())

    def issue(self, appraisal_id: int, now: datetime | None = None) -> tuple[str, datetime]:
        now = now or datetime.now(timezone.utc)
        expires_at = now + self.ttl
        payload = {"a": appraisal_id, "e": int(expires_at.timestamp()), "n": secrets.token_hex(4)}
        body = _b64e(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        return f"{body}.{self._sign(body)}", expires_at

    def verify(self, token: str | None, now: datetime | None = None) -> dict[str, Any]:
        if not token or token.count(".") != 1:
            raise token_error()
        body, sig = token.split(".")
        if not hmac.compare_digest(sig, self._sign(body)):
            raise token_error()
        try:
            payload = json.loads(_b64d(body))
        except ValueError:
            raise token_error() from None
        if not isinstance(payload, dict) or not isinstance(payload.get("a"), int) or not isinstance(payload.get("e"), int):
            raise token_error()
        now = now or datetime.now(timezone.utc)
        if payload["e"] <= int(now.timestamp()):
            raise token_error()
        payload["expires_at"] = datetime.fromtimestamp(payload["e"], timezone.utc)
        return payload
