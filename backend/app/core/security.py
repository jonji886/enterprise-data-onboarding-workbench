from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from app.core.config import settings

_PBKDF2_ITERATIONS = 120_000
_TOKEN_VERSION = "v1"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algo, iterations, salt_hex, digest_hex = encoded.split("$")
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def create_access_token(subject: str, tenant_id: str, role: str, ttl_hours: int | None = None) -> tuple[str, int]:
    now = int(time.time())
    expires_at = now + int((ttl_hours or settings.auth_token_ttl_hours) * 3600)
    payload = {
        "sub": subject,
        "tenant": tenant_id,
        "role": role,
        "iat": now,
        "exp": expires_at,
        "jti": secrets.token_hex(8),
        "v": _TOKEN_VERSION,
    }
    body = _b64encode(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(settings.auth_secret.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64encode(sig)}", expires_at


class TokenError(Exception):
    pass


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        body, sig = token.split(".")
    except ValueError as exc:
        raise TokenError("malformed token") from exc
    expected = hmac.new(settings.auth_secret.encode(), body.encode(), hashlib.sha256).digest()
    try:
        provided = _b64decode(sig)
    except Exception as exc:  # noqa: BLE001
        raise TokenError("malformed signature") from exc
    if not hmac.compare_digest(expected, provided):
        raise TokenError("invalid signature")
    try:
        payload = json.loads(_b64decode(body))
    except Exception as exc:  # noqa: BLE001
        raise TokenError("malformed payload") from exc
    if payload.get("exp", 0) < int(time.time()):
        raise TokenError("token expired")
    if payload.get("v") != _TOKEN_VERSION:
        raise TokenError("unsupported token version")
    return payload
