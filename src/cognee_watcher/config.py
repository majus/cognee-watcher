from __future__ import annotations

from pathlib import Path

from pydantic import Field, HttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    cognee_url: HttpUrl = Field(..., description="Base URL of the Cognee server.")
    cognee_api_key: str = Field(..., min_length=1, description="API key for the watcher's user.")
    cognee_dataset: str = Field(..., min_length=1, description="Dataset name to scope all writes.")

    watch_root: Path = Field(..., description="Local directory to watch (recursive).")

    debounce_ms: int = Field(1000, ge=0, description="Coalesce window for bursty edits.")
    reconcile_interval_sec: int = Field(
        3600, ge=0, description="Periodic drift-repair sweep; 0 disables."
    )

    log_level: str = Field("info")
    ignore_globs: str = Field(
        ".*,*.tmp,*.swp,*.swx,*~,*.part",
        description="Comma-separated globs to skip.",
    )

    request_timeout_sec: float = Field(30.0, gt=0)
    max_retries: int = Field(6, ge=0)
    retry_max_backoff_sec: float = Field(60.0, gt=0)

    healthz_port: int | None = Field(None, description="Enable /healthz on this port.")
    metrics_port: int | None = Field(None, description="Enable /metrics on this port.")

    @field_validator("watch_root")
    @classmethod
    def _watch_root_must_exist(cls, v: Path) -> Path:
        v = v.expanduser().resolve()
        if not v.is_dir():
            raise ValueError(f"watch_root does not exist or is not a directory: {v}")
        return v

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, v: str) -> str:
        levels = {"debug", "info", "warn", "warning", "error", "critical"}
        if v.lower() not in levels:
            raise ValueError(f"log_level must be one of {levels}")
        return v.lower()

    @property
    def ignore_glob_list(self) -> list[str]:
        return [g.strip() for g in self.ignore_globs.split(",") if g.strip()]

    @property
    def cognee_base(self) -> str:
        return str(self.cognee_url).rstrip("/")
