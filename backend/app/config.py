"""Application configuration loaded from environment variables."""

from functools import lru_cache
import os
from pathlib import Path
from typing import List
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_mcp_server_url() -> str:
    return f"http://127.0.0.1:{os.environ.get('PORT', '8000')}/mcp"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: str = "sqlite:///./twiggy_genie.db"

    @field_validator("database_url", mode="before")
    @classmethod
    def configure_postgres_url(cls, value: str) -> str:
        if not isinstance(value, str):
            return value

        parts = urlsplit(value)
        if parts.scheme not in {
            "postgres",
            "postgresql",
            "postgresql+psycopg",
            "postgresql+psycopg2",
        }:
            return value

        local_hosts = {"localhost", "127.0.0.1", "::1", "db"}
        is_local = (parts.hostname or "").lower() in local_hosts
        query = parse_qsl(parts.query, keep_blank_values=True)
        sslmode = next((v.lower() for k, v in query if k == "sslmode"), None)
        if not is_local and sslmode in (None, "disable"):
            query = [(k, v) for k, v in query if k != "sslmode"]
            query.append(("sslmode", "require"))

        return urlunsplit(
            parts._replace(
                scheme="postgresql+psycopg",
                query=urlencode(query),
            )
        )

    # Auth
    jwt_secret_key: str = "dev-only-secret-change-in-production-32bytes"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 1440

    # Confirmation & guardrails
    confirmation_expire_minutes: int = 10
    high_value_threshold_inr: float = 2000.0

    # Delivery pricing & ETA
    delivery_fee_inr: float = 30.0
    free_delivery_threshold_inr: float = 499.0
    tax_rate: float = 0.05

    # Order lifecycle simulator (seconds per step; 0 disables time-based auto-advance)
    order_sim_interval_seconds: int = 15

    # Gemini AI Agent
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_api_version: str = ""
    gemini_rpm_limit: int = Field(default=12, ge=1, le=1000)
    gemini_max_retries: int = Field(default=4, ge=0, le=10)
    gemini_retry_base_seconds: float = Field(default=2.0, gt=0)
    gemini_retry_max_seconds: float = Field(default=65.0, gt=0)

    # MCP Server endpoint for Genie agent
    mcp_server_url: str = Field(default_factory=_default_mcp_server_url)

    # CORS
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Dataset location
    dataset_dir: str = str(
        Path(__file__).resolve().parents[2] / "data" / "raw" / "twiggy_genie_v1"
    )

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
