"""Application settings. This is the ONLY module that reads environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
MAX_LLM_TEMPERATURE = 0.2
MAX_SAME_MODEL_RETRIES = 2

AppEnv = Literal["development", "test", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Settings(BaseSettings):
    """Typed, validated configuration loaded from environment variables at startup."""

    model_config = SettingsConfigDict(extra="ignore", frozen=True)

    # --- App -------------------------------------------------------------
    app_env: AppEnv = "development"
    log_level: LogLevel = "INFO"
    log_format: Literal["json", "console"] = "json"

    # --- LLM (Groq only) -------------------------------------------------
    groq_api_key: SecretStr | None = None
    llm_default_model: str | None = None
    llm_auto_fallback: bool = True
    llm_temperature: float = Field(default=0.1, ge=0.0, le=MAX_LLM_TEMPERATURE)
    llm_max_tokens: int = Field(default=1024, gt=0)
    llm_timeout_s: float = Field(default=30.0, gt=0)
    llm_max_retries: int = Field(default=MAX_SAME_MODEL_RETRIES, ge=0, le=MAX_SAME_MODEL_RETRIES)
    llm_backoff_base_s: float = Field(default=0.5, ge=0)
    llm_breaker_failure_threshold: int = Field(default=5, gt=0)
    llm_breaker_open_s: float = Field(default=30.0, gt=0)
    models_config_path: Path = BACKEND_ROOT / "config" / "models.yaml"
    prompt_explain_version: str = "explain.v1"
    prompt_optimize_version: str = "optimize.v1"
    # Optimizations return a whole code file, so they get a larger budget than explanations.
    llm_optimize_max_tokens: int = Field(default=2048, gt=0)

    # --- Database (SQLite only) -------------------------------------------
    database_url: str = "sqlite+aiosqlite:///./data/app.db"
    backup_dir: Path = Path("backups")
    backup_keep: int = Field(default=7, gt=0)
    retention_days: int = Field(default=30, gt=0)
    retention_batch_size: int = Field(default=500, gt=0)

    # --- Input limits -------------------------------------------------------
    max_code_bytes: int = Field(default=20_480, gt=0)
    max_code_lines: int = Field(default=400, gt=0)
    max_request_bytes: int = Field(default=65_536, gt=0)

    # --- Cache ----------------------------------------------------------------
    cache_ttl_seconds: int = Field(default=86_400, gt=0)

    # --- Rate limits (per client, per minute; in-process) ----------------------
    rate_limit_explain_per_minute: int = Field(default=10, gt=0)
    rate_limit_analyze_per_minute: int = Field(default=60, gt=0)
    rate_limit_feedback_per_minute: int = Field(default=20, gt=0)
    rate_limit_global_per_minute: int = Field(default=120, gt=0)

    # --- CORS -------------------------------------------------------------------
    cors_allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- Feature flags (default off) ----------------------------------------------
    feature_history: bool = False
    feature_feedback: bool = False
    feature_optimize_diff: bool = False

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        """Accept a comma-separated string, as written in `.env`."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @model_validator(mode="after")
    def _require_key_in_production(self) -> "Settings":
        if self.app_env == "production" and self.groq_api_key is None:
            raise ValueError("GROQ_API_KEY is required when APP_ENV=production")
        return self

    @property
    def is_production(self) -> bool:
        """Whether the app runs with production safety checks."""
        return self.app_env == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, loaded once from the environment."""
    return Settings()
