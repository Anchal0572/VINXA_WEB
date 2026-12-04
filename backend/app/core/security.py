from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import uuid
from typing import Any, Literal

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Cookie, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models.user import User
from app.services.crud import get_or_create_default_owner

COOKIE_NAME = "vinxa_token"
CSRF_COOKIE_NAME = "vinxa_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, stored: str) -> bool:
    """Verify a password against an Argon2id hash (with legacy PBKDF2 fallback)."""
    if stored.startswith("$argon2"):
        try:
            return _password_hasher.verify(stored, password)
        except (VerifyMismatchError, InvalidHashError):
            return False

    # Legacy PBKDF2 fallback (salt_hex:dk_hex)
    if ":" not in stored:
        return False
    salt_hex, dk_hex = stored.split(":", 1)
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return hmac.compare_digest(actual, expected)


def create_access_token(user_id: uuid.UUID, email: str) -> str:
    """Create a signed HS256 JWT for the given user."""
    settings = get_settings()
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "iat": now,
        "exp": now + settings.JWT_EXPIRY_SECONDS,
    }
    return str(jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256"))


def decode_access_token(token: str) -> uuid.UUID | None:
    """Validate and decode an HS256 JWT, returning the user UUID or None."""
    settings = get_settings()
    try:
        data = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
        return uuid.UUID(str(data["sub"]))
    except Exception:
        return None


def _cookie_security_flags() -> tuple[bool, Literal["lax", "strict", "none"]]:
    """Return (secure, samesite) flags supporting HTTPS cross-origin deployments."""
    settings = get_settings()
    secure = (
        settings.APP_ENV.lower() == "production"
        or settings.PUBLIC_BASE_URL.lower().startswith("https://")
    )
    samesite_mode: Literal["lax", "strict", "none"] = "none" if secure else "lax"
    return secure, samesite_mode


def set_csrf_cookie(response: Response, csrf_token: str | None = None) -> str:
    """Set the double-submit CSRF cookie and expose its value via X-CSRF-Token header."""
    settings = get_settings()
    secure, samesite_mode = _cookie_security_flags()
    token = csrf_token or secrets.token_urlsafe(32)
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=token,
        httponly=False,
        secure=secure,
        samesite=samesite_mode,
        max_age=settings.JWT_EXPIRY_SECONDS,
        path="/",
    )
    response.headers[CSRF_HEADER_NAME] = token
    return token


def set_auth_cookies(response: Response, token: str) -> str:
    """Set httpOnly JWT cookie and readable double-submit CSRF cookie."""
    settings = get_settings()
    secure, samesite_mode = _cookie_security_flags()
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=secure,
        samesite=samesite_mode,
        max_age=settings.JWT_EXPIRY_SECONDS,
        path="/",
    )
    return set_csrf_cookie(response)


def clear_auth_cookies(response: Response) -> None:
    """Clear auth and CSRF cookies."""
    settings = get_settings()
    secure = (
        settings.APP_ENV.lower() == "production"
        or settings.PUBLIC_BASE_URL.lower().startswith("https://")
    )
    samesite_mode: Literal["lax", "strict", "none"] = "none" if secure else "lax"
    response.delete_cookie(key=COOKIE_NAME, path="/", secure=secure, samesite=samesite_mode)
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/", secure=secure, samesite=samesite_mode)


def _extract_token(
    vinxa_token: str | None,
    authorization: str | None,
) -> str | None:
    if vinxa_token:
        return vinxa_token
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def get_current_user_strict(
    vinxa_token: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    """Require a valid JWT session cookie or Bearer token."""
    token = _extract_token(vinxa_token, authorization)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated.",
        )
    user_id = decode_access_token(token)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
        )
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found.",
        )
    return user


def get_current_user(
    request: Request,
    vinxa_token: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    """Resolve the active user for per-user data isolation.

    If a JWT token is present, it is strictly validated and that user is returned.
    If no token is present, raises 401 when REQUIRE_AUTH=True or APP_ENV=='production';
    otherwise returns the workspace default owner in dev/demo mode so every query
    remains strictly scoped to owner_id.
    """
    token = _extract_token(vinxa_token, authorization)
    if token:
        user_id = decode_access_token(token)
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token.",
            )
        user = db.get(User, user_id)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found.",
            )
        request.state.user_id = str(user.id)
        return user

    settings = get_settings()
    if settings.REQUIRE_AUTH or settings.APP_ENV.lower() == "production":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    owner = get_or_create_default_owner(db)
    request.state.user_id = str(owner.id)
    return owner
