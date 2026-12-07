import base64
import binascii
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import deque
from getpass import getpass

from fastapi import Header, HTTPException, Request, Response

from app.core.config import (
    ADMIN_PASSWORD_HASH,
    ADMIN_USERNAME,
    APP_ENV,
    AUTH_COOKIE_SECURE,
    AUTH_SECRET_KEY,
    AUTH_SESSION_SECONDS,
    CORS_ORIGINS,
    MAX_UPLOAD_BYTES,
)


AUTH_COOKIE = "care_guide_session"
CSRF_COOKIE = "care_guide_csrf"
PASSWORD_HASH_ITERATIONS = 600_000
LOGIN_WINDOW_SECONDS = 900
LOGIN_FAILURE_LIMIT = 5
_login_failures: dict[str, deque[float]] = {}
_login_lock = threading.Lock()


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    password_hash = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PASSWORD_HASH_ITERATIONS,
    )
    return f"{_b64encode(salt)}${_b64encode(password_hash)}"


def parse_password_hash(encoded_hash: str) -> tuple[bytes, bytes]:
    encoded_salt, encoded_expected = encoded_hash.split("$", maxsplit=1)
    salt = _b64decode(encoded_salt)
    expected = _b64decode(encoded_expected)
    if len(salt) != 16 or len(expected) != hashlib.sha256().digest_size:
        raise ValueError("Invalid password hash")
    return salt, expected


def verify_password(password: str, encoded_hash: str) -> bool:
    try:
        salt, expected = parse_password_hash(encoded_hash)
    except (AttributeError, ValueError):
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PASSWORD_HASH_ITERATIONS,
    )
    return hmac.compare_digest(actual, expected)


def validate_auth_configuration() -> None:
    if not ADMIN_USERNAME or not ADMIN_PASSWORD_HASH or len(AUTH_SECRET_KEY.encode("utf-8")) < 32:
        raise RuntimeError(
            "Admin authentication is not configured. Set ADMIN_USERNAME, "
            "ADMIN_PASSWORD_HASH, and a 32-byte AUTH_SECRET_KEY in .env."
        )
    if AUTH_SESSION_SECONDS < 60:
        raise RuntimeError("AUTH_SESSION_SECONDS must be at least 60.")
    if MAX_UPLOAD_BYTES < 1:
        raise RuntimeError("MAX_UPLOAD_BYTES must be positive.")
    if APP_ENV == "production" and not AUTH_COOKIE_SECURE:
        raise RuntimeError("AUTH_COOKIE_SECURE must be true in production.")
    if APP_ENV == "production" and not CORS_ORIGINS:
        raise RuntimeError("Set explicit trusted frontend origins in CORS_ORIGINS for production.")
    if "*" in CORS_ORIGINS:
        raise RuntimeError("CORS_ORIGINS must list trusted origins explicitly; wildcards are not allowed.")
    try:
        parse_password_hash(ADMIN_PASSWORD_HASH)
    except (AttributeError, ValueError):
        raise RuntimeError("ADMIN_PASSWORD_HASH is not a valid Care Guide password hash.")


def create_session_token(username: str) -> str:
    now = int(time.time())
    payload = _b64encode(json.dumps({
        "iss": "care-guide",
        "sub": username,
        "role": "admin",
        "iat": now,
        "exp": now + AUTH_SESSION_SECONDS,
    }, separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(
        AUTH_SECRET_KEY.encode("utf-8"),
        payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{payload}.{_b64encode(signature)}"


def verify_session_token(token: str) -> dict | None:
    try:
        if len(token) > 4096:
            return None
        payload, encoded_signature = token.split(".", maxsplit=1)
        actual_signature = _b64decode(encoded_signature)
        expected_signature = hmac.new(
            AUTH_SECRET_KEY.encode("utf-8"),
            payload.encode("ascii"),
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(actual_signature, expected_signature):
            return None
        claims = json.loads(_b64decode(payload))
        if (
            claims.get("iss") != "care-guide"
            or claims.get("role") != "admin"
            or claims.get("sub") != ADMIN_USERNAME
            or not isinstance(claims.get("exp"), int)
            or claims["exp"] <= int(time.time())
        ):
            return None
        return claims
    except (
        AttributeError,
        binascii.Error,
        UnicodeDecodeError,
        ValueError,
        TypeError,
        json.JSONDecodeError,
    ):
        return None


def _attempt_key(request: Request) -> str:
    client = request.client
    return client.host if client else "unknown"


def _is_rate_limited(key: str, now: float) -> bool:
    with _login_lock:
        attempts = _login_failures.get(key)
        if attempts is None:
            return False
        while attempts and now - attempts[0] >= LOGIN_WINDOW_SECONDS:
            attempts.popleft()
        if not attempts:
            _login_failures.pop(key, None)
            return False
        return len(attempts) >= LOGIN_FAILURE_LIMIT


def _record_login_failure(key: str, now: float) -> None:
    with _login_lock:
        attempts = _login_failures.setdefault(key, deque())
        while attempts and now - attempts[0] >= LOGIN_WINDOW_SECONDS:
            attempts.popleft()
        attempts.append(now)


def _clear_login_failures(key: str) -> None:
    with _login_lock:
        _login_failures.pop(key, None)


def set_auth_cookies(response: Response, token: str, csrf_token: str) -> None:
    common = {
        "httponly": True,
        "secure": AUTH_COOKIE_SECURE,
        "samesite": "strict",
        "path": "/api",
        "max_age": AUTH_SESSION_SECONDS,
    }
    response.set_cookie(AUTH_COOKIE, token, **common)
    response.set_cookie(CSRF_COOKIE, csrf_token, **common)
    response.headers["Cache-Control"] = "no-store"


async def require_admin(
    request: Request,
    csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> dict:
    token = request.cookies.get(AUTH_COOKIE, "")
    claims = verify_session_token(token)
    if claims is None:
        raise HTTPException(401, "Admin sign-in is required.")

    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        cookie_token = request.cookies.get(CSRF_COOKIE, "")
        if not cookie_token or not csrf_header or not hmac.compare_digest(cookie_token, csrf_header):
            raise HTTPException(403, "CSRF token is missing or invalid.")
    return claims


if __name__ == "__main__":
    password = getpass("New admin password (minimum 12 characters): ")
    if len(password) < 12:
        raise SystemExit("Admin password must contain at least 12 characters.")
    confirmation = getpass("Confirm admin password: ")
    if not hmac.compare_digest(password, confirmation):
        raise SystemExit("Passwords do not match.")
    print(hash_password(password))
