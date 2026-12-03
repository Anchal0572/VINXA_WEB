from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # App
    APP_NAME: str = "VINXA"
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"
    MOCK_MODE: bool = True
    PUBLIC_BASE_URL: str = "http://localhost:8000"
    CORS_ORIGINS: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # Database & Redis
    DATABASE_URL: str = "postgresql+psycopg://vinxa:vinxa@postgres:5432/vinxa"
    REDIS_URL: str = "redis://redis:6379/0"

    # Auth & Security
    JWT_SECRET: str = "change-me-in-production"
    JWT_EXPIRY_SECONDS: int = 86400 * 7
    REQUIRE_AUTH: bool = False
    CSRF_ENABLED: bool = True
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_PER_MINUTE: int = 120
    AUTH_RATE_LIMIT_PER_MINUTE: int = 20

    # Database & Redis Pool
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1800
    LLM_CACHE_TTL_SEC: int = 600

    # Recall.ai
    RECALL_API_KEY: str = ""
    RECALL_BASE_URL: str = "https://us-west-2.recall.ai/api/v1"
    RECALL_WEBHOOK_SECRET: str = ""

    # STT
    STT_PROVIDER: Literal["deepgram", "assemblyai"] = "deepgram"
    DEEPGRAM_API_KEY: str = ""
    ASSEMBLYAI_API_KEY: str = ""

    # LLM & Embeddings
    LLM_PROVIDER: Literal["gemini", "openai", "anthropic"] = "gemini"
    GEMINI_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    EMBEDDING_MODEL: str = "gemini-embedding-001"
    EMBEDDING_DIM: int = 768

    # Email
    RESEND_API_KEY: str = ""
    MAIL_FROM: str = "VINXA <noreply@vinxa.ai>"

    # Optional notifications
    TELEGRAM_BOT_TOKEN: str = ""


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
