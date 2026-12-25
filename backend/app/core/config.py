"""Typed application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.ranking import (
    DEFAULT_LIST_SORT_MODE,
    DEFAULT_LIST_STORE_TIEBREAK,
    DEFAULT_OFFER_RANK_ORDER,
    VALID_LIST_ORDER_WITHIN_RANK,
    VALID_LIST_SORT_MODES,
    parse_offer_rank_order,
    parse_store_tiebreak,
)

DEFAULT_JWT_PLACEHOLDER = "CHANGE_ME_TO_A_LONG_RANDOM_HEX_SECRET"


class Settings(BaseSettings):
    """Central configuration model validated via Pydantic v2.

    Every secret and environment-specific setting is supplied via `.env` or
    process environment variables. Missing AI or channel credentials keep those
    integrations safely disabled or in deterministic fallback mode.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application & CORS
    app_name: str = "FreePlay"
    app_env: str = "development"
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    demo_mode: bool = False
    demo_allow_live_send: bool = False
    serve_frontend: bool = True

    # Database (SQLite default; MySQL-ready via DATABASE_URL)
    database_url: str = "sqlite:///./freeplay.db"

    # Admin authentication
    admin_username: str = "admin"
    admin_password_hash: str = ""
    jwt_secret_key: str = DEFAULT_JWT_PLACEHOLDER
    jwt_expire_minutes: int = Field(default=60, ge=5, le=1440)
    admin_login_rate_limit_per_minute: int = Field(default=5, ge=1, le=60)

    # Google Gemini AI (model name strictly comes from env var GEMINI_MODEL)
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    gemini_timeout_seconds: float = Field(default=8.0, gt=0.5, le=60.0)
    # Per-process Gemini RPM budget (assumes a single Uvicorn worker; 0 disables)
    gemini_max_rpm: int = Field(default=12, ge=0, le=1000)
    gemini_summary_reserved_rpm: int = Field(default=3, ge=0, le=1000)
    gemini_cooldown_seconds: float = Field(default=60.0, ge=0.0, le=3600.0)
    gemini_daily_cooldown_seconds: float = Field(default=600.0, ge=0.0, le=86400.0)

    # Ingestion & scheduler settings
    enable_scheduler: bool = True
    poll_interval_minutes: int = Field(default=30, ge=5, le=1440)
    expiry_interval_minutes: int = Field(default=15, ge=1, le=1440)
    enrich_job_interval_minutes: int = Field(default=10, ge=1, le=1440)
    enrich_job_batch: int = Field(default=3, ge=1, le=50)
    http_timeout_seconds: float = Field(default=10.0, gt=0.5, le=60.0)
    user_agent: str = "FreePlay/1.0 (+University-of-Vavuniya-TICT3153; Official-API-Client)"
    gamerpower_base_url: str = "https://www.gamerpower.com/api"
    cheapshark_base_url: str = "https://www.cheapshark.com/api/1.0"
    rss_feeds: str = "https://www.gamerpower.com/rss/pc"
    reconcile_miss_threshold: int = Field(default=2, ge=1, le=20)
    reconcile_min_ratio: float = Field(default=0.5, ge=0.0, le=1.0)
    reconcile_max_expire_ratio: float = Field(default=0.30, gt=0.0, le=1.0)
    reconcile_max_expire_abs: int = Field(default=10, ge=1, le=1000)

    # Public API rate limiting
    chat_rate_limit_per_minute: int = Field(default=10, ge=1, le=300)

    # Messaging channels (feature-flagged off by default)
    enable_telegram: bool = False
    telegram_bot_token: str | None = None
    telegram_channel_id: str | None = None
    telegram_channel_url: str | None = None
    telegram_admin_chat_id: str | None = None
    telegram_connect_timeout_seconds: float = Field(default=15.0, gt=0.5, le=120.0)
    telegram_read_timeout_seconds: float = Field(default=15.0, gt=0.5, le=120.0)
    telegram_write_timeout_seconds: float = Field(default=15.0, gt=0.5, le=120.0)
    telegram_list_max_items: int = Field(default=6, ge=1, le=20)
    telegram_split_pause_seconds: float = Field(default=0.4, ge=0.0, le=10.0)

    enable_discord: bool = False
    discord_bot_token: str | None = None
    discord_channel_id: str | None = None
    discord_webhook_url: str | None = None
    # Optional dev-only guild ID for instant slash-command sync
    discord_guild_id: str | None = None
    discord_invite_url: str | None = None
    discord_list_max_items: int = Field(default=5, ge=1, le=20)

    # Broadcast dispatcher, flood guard & admin alerts
    broadcast_interval_minutes: int = Field(default=5, ge=1, le=1440)
    broadcast_max_age_hours: int = Field(default=48, ge=1, le=720)
    broadcast_max_per_sweep: int = Field(default=5, ge=1, le=100)
    broadcast_send_delay_seconds: float = Field(default=3.0, ge=0.0, le=60.0)
    # Per-game timeout (seconds) for pre-broadcast AI summary enrichment
    broadcast_enrich_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    broadcast_max_retries: int = Field(default=3, ge=1, le=10)
    broadcast_max_total_attempts: int = Field(default=5, ge=1, le=50)
    broadcast_retry_base_seconds: float = Field(default=1.0, gt=0.0, le=30.0)
    broadcast_retry_max_seconds: float = Field(default=30.0, gt=0.0, le=300.0)
    admin_alert_failure_threshold: int = Field(default=3, ge=1, le=50)
    admin_alert_cooldown_seconds: float = Field(default=900.0, ge=0.0, le=86400.0)

    # Offer classification & list ranking
    offer_rank_order: str = ",".join(DEFAULT_OFFER_RANK_ORDER)
    list_sort_mode: str = DEFAULT_LIST_SORT_MODE
    list_store_tiebreak: str = ",".join(DEFAULT_LIST_STORE_TIEBREAK)
    list_order_within_rank: str = "time"

    # Extended channels (deferred until Core MVP is stable)
    enable_meta: bool = False
    enable_whatsapp: bool = False

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean allowlist."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def rss_feeds_list(self) -> list[str]:
        """Parse comma-separated RSS feed URLs into a list."""
        return [feed.strip() for feed in self.rss_feeds.split(",") if feed.strip()]

    @property
    def offer_rank_order_list(self) -> tuple[str, ...]:
        """Parse configured OFFER_RANK_ORDER into validated canonical category names."""
        return parse_offer_rank_order(self.offer_rank_order)

    @property
    def list_store_tiebreak_list(self) -> tuple[str, ...]:
        """Parse configured LIST_STORE_TIEBREAK into lowercase store slugs."""
        return parse_store_tiebreak(self.list_store_tiebreak)

    @property
    def discord_guild_id_int(self) -> int | None:
        """Return parsed Discord guild ID when configured, else None."""
        raw = (self.discord_guild_id or "").strip()
        if not raw:
            return None
        return int(raw)

    @property
    def discord_channel_id_int(self) -> int | None:
        """Return parsed numeric Discord channel ID when valid, else None."""
        raw = (self.discord_channel_id or "").strip()
        if not raw or not raw.isdigit():
            return None
        value = int(raw)
        return value if value > 0 else None

    @property
    def is_ai_configured(self) -> bool:
        """Return True only when both Gemini API key and model name are set."""
        return bool(
            self.gemini_api_key
            and self.gemini_api_key.strip()
            and self.gemini_model
            and self.gemini_model.strip()
        )

    @model_validator(mode="after")
    def validate_production_cors(self) -> "Settings":
        """Disallow wildcard CORS origins when running in production mode."""
        if self.app_env.strip().lower() == "production" and "*" in self.cors_origins_list:
            raise ValueError("Wildcard '*' in CORS_ORIGINS is not allowed in production.")
        return self

    @model_validator(mode="after")
    def validate_discord_ids(self) -> "Settings":
        """Ensure non-empty DISCORD_GUILD_ID is a positive integer snowflake."""
        raw_guild = (self.discord_guild_id or "").strip()
        if raw_guild and (not raw_guild.isdigit() or int(raw_guild) <= 0):
            raise ValueError("DISCORD_GUILD_ID must be a positive integer Discord server ID.")
        return self

    @model_validator(mode="after")
    def validate_ranking_settings(self) -> "Settings":
        """Validate OFFER_RANK_ORDER, LIST_SORT_MODE, LIST_STORE_TIEBREAK, and order mode."""
        parse_offer_rank_order(self.offer_rank_order)
        parse_store_tiebreak(self.list_store_tiebreak)
        mode = self.list_sort_mode.strip().lower()
        if mode not in VALID_LIST_SORT_MODES:
            allowed = ", ".join(sorted(VALID_LIST_SORT_MODES))
            raise ValueError(f"LIST_SORT_MODE must be one of: {allowed}.")
        self.list_sort_mode = mode
        within = self.list_order_within_rank.strip().lower()
        if within not in VALID_LIST_ORDER_WITHIN_RANK:
            allowed_within = ", ".join(sorted(VALID_LIST_ORDER_WITHIN_RANK))
            raise ValueError(f"LIST_ORDER_WITHIN_RANK must be one of: {allowed_within}.")
        self.list_order_within_rank = within
        return self


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance for dependency injection."""
    return Settings()
