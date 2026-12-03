from __future__ import annotations

import secrets

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    CSRF_COOKIE_NAME,
    clear_auth_cookies,
    create_access_token,
    get_current_user,
    get_current_user_strict,
    hash_password,
    set_auth_cookies,
    verify_password,
)
from app.db.session import get_db
from app.models.user import User
from app.schemas.user import UserCreate, UserRead
from app.services.crud import create_user, get_user_by_email

router = APIRouter(prefix="/api/auth", tags=["auth"])


class SignupRequest(BaseModel):
    """Request body for user registration."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=255)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Name must not be blank.")
        return cleaned


class LoginRequest(BaseModel):
    """Request body for email+password login."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


@router.get("/csrf")
def csrf_token_endpoint(response: Response) -> dict[str, str]:
    """Issue a double-submit CSRF cookie and return the token."""
    settings = get_settings()
    token = secrets.token_urlsafe(32)
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=token,
        httponly=False,
        secure=settings.APP_ENV.lower() == "production",
        samesite="lax",
        max_age=settings.JWT_EXPIRY_SECONDS,
        path="/",
    )
    return {"csrf_token": token}


@router.post("/signup", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def signup_endpoint(
    payload: SignupRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> UserRead:
    """Register a new user with Argon2id hashing and issue httpOnly JWT + CSRF cookies."""
    existing = get_user_by_email(db, payload.email)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = create_user(
        db,
        UserCreate(
            email=payload.email,
            password_hash=hash_password(payload.password),
            name=payload.name,
        ),
    )
    set_auth_cookies(response, create_access_token(user.id, user.email))
    return UserRead.model_validate(user)


@router.post("/login", response_model=UserRead)
def login_endpoint(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> UserRead:
    """Authenticate with email + password and set httpOnly JWT + CSRF cookies."""
    user = get_user_by_email(db, payload.email)
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    set_auth_cookies(response, create_access_token(user.id, user.email))
    return UserRead.model_validate(user)


@router.post("/logout")
def logout_endpoint(response: Response) -> dict[str, str]:
    """Clear the JWT session and CSRF cookies."""
    clear_auth_cookies(response)
    return {"status": "logged_out"}


@router.get("/me", response_model=UserRead)
def me_endpoint(current_user: User = Depends(get_current_user_strict)) -> UserRead:
    """Return the currently authenticated user from the httpOnly JWT cookie."""
    return UserRead.model_validate(current_user)


class UserSettingsRead(BaseModel):
    """Global user preferences for output language and PII redaction."""

    output_language: str
    pii_redaction_enabled: bool
    pii_keep_original: bool


class UserSettingsUpdate(BaseModel):
    """Update global user preferences."""

    output_language: Literal["en", "hi", "hinglish"] | None = None
    pii_redaction_enabled: bool | None = None
    pii_keep_original: bool | None = None


@router.get("/settings", response_model=UserSettingsRead)
def get_user_settings_endpoint(
    current_user: User = Depends(get_current_user),
) -> UserSettingsRead:
    """Get output language and PII redaction settings for the current user."""
    return UserSettingsRead(
        output_language=current_user.output_language,
        pii_redaction_enabled=current_user.pii_redaction_enabled,
        pii_keep_original=current_user.pii_keep_original,
    )


@router.patch("/settings", response_model=UserSettingsRead)
def update_user_settings_endpoint(
    payload: UserSettingsUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserSettingsRead:
    """Update output language and PII redaction settings for the current user."""
    if payload.output_language is not None:
        current_user.output_language = payload.output_language
    if payload.pii_redaction_enabled is not None:
        current_user.pii_redaction_enabled = payload.pii_redaction_enabled
    if payload.pii_keep_original is not None:
        current_user.pii_keep_original = payload.pii_keep_original
    db.commit()
    db.refresh(current_user)
    return UserSettingsRead(
        output_language=current_user.output_language,
        pii_redaction_enabled=current_user.pii_redaction_enabled,
        pii_keep_original=current_user.pii_keep_original,
    )
