"""Application settings, loaded from environment variables (prefix ``EI_``)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class ObjectStoreKind(StrEnum):
    S3 = "s3"  # MinIO or any S3-compatible store
    LOCAL = "local"  # filesystem directory; single-host development and tests


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EI_", env_file=".env", extra="ignore")

    environment: Environment = Environment.DEVELOPMENT
    log_level: str = "INFO"

    database_url: SecretStr = Field(
        description="SQLAlchemy async URL, e.g. postgresql+asyncpg://user:pass@host/db",
    )

    clickhouse_host: str = "localhost"
    clickhouse_port: int = 8123
    clickhouse_user: str = "default"
    clickhouse_password: SecretStr = SecretStr("")
    clickhouse_secure: bool = False

    jwt_secret: SecretStr
    jwt_issuer: str = "eduintel"
    access_token_ttl_seconds: int = Field(default=900, ge=60, le=3600)
    refresh_token_ttl_seconds: int = Field(default=7 * 24 * 3600, ge=3600)

    cookie_secure: bool = True
    cookie_domain: str | None = None

    login_max_failed_attempts: int = Field(default=5, ge=1)
    login_lockout_seconds: int = Field(default=900, ge=60)

    require_mfa_for_privileged: bool = True
    mfa_issuer: str = "EduIntelligence"

    # --- Data platform (Phase 2)
    code_version: str = Field(default="dev", description="Git SHA recorded in dataset lineage")
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    object_store: ObjectStoreKind = ObjectStoreKind.S3
    s3_endpoint: str = "localhost:9000"
    s3_access_key: SecretStr = SecretStr("")
    s3_secret_key: SecretStr = SecretStr("")
    s3_bucket: str = "eduintel-quarantine"
    s3_secure: bool = False
    local_store_path: str = "./var/object-store"
    upload_max_mb: int = Field(default=200, ge=1, le=2048)
    upload_retention_days: int = Field(default=7, ge=1)
    import_chunk_rows: int = Field(default=50_000, ge=100)
    import_max_reject_ratio: float = Field(default=0.02, ge=0, le=1)
    gold_min_cell_size: int = Field(default=10, ge=2)
    ml_max_training_rows: int = Field(default=1_000_000, ge=1_000)
    worker_max_jobs: int = Field(default=4, ge=1, le=32)  # concurrent worker jobs

    # --- Production hardening (Phase 8)
    data_encryption_key: SecretStr | None = Field(
        default=None, description="Fernet key for secrets at rest; required in production"
    )
    sentry_dsn: SecretStr | None = None
    metrics_enabled: bool = True

    # --- Backups and local storage (docs/BACKUP_STRATEGY.md, STORAGE_STRATEGY.md)
    backup_root: str = "/backups"
    backup_keyring: str = "/keys"
    backup_key_id: str = "k1"
    backup_chunk_mib: int = Field(default=19, ge=1, le=1900)  # Bot API download limit is 20 MB
    backup_zstd_level: int = Field(default=3, ge=1, le=19)
    backup_local_keep: int = Field(default=2, ge=1)
    backup_min_free_gib: float = Field(default=2.0, gt=0)
    disk_warning_gib: float = Field(default=20.0, gt=0)
    disk_critical_gib: float = Field(default=5.0, gt=0)
    backup_status_file: str = "/backup-status/status.json"  # API side, read-only mount
    external_backup_dir: str | None = None  # mount point of the external disk (/external)
    external_keep: int = Field(default=8, ge=1)

    # --- Pull sync from an eduexport source (docs/SYNC_ENGINE.md). Disabled when unset.
    eduexport_url: str | None = None
    eduexport_key_id: str | None = None
    eduexport_secret: SecretStr | None = None
    eduexport_source_id: str | None = None  # EduIntelligence data source the data lands in
    eduexport_page_size: int = Field(default=5000, ge=1, le=5000)
    eduexport_batch_records: int = Field(default=50_000, ge=100)
    # Unused since the desktop scheduler (interval lives in scheduler_state); kept so
    # existing .env files still validate.
    eduexport_interval_hours: int = Field(default=6, ge=1, le=168)
    # Real (non-synthetic) learner data may only be pulled after explicit approval
    # (legal gate, docs/DATA_GOVERNANCE.md §7). Never default this to true.
    eduexport_real_data_approved: bool = False

    @property
    def eduexport_enabled(self) -> bool:
        return bool(
            self.eduexport_url
            and self.eduexport_key_id
            and self.eduexport_secret
            and self.eduexport_source_id
        )

    # --- Telegram off-site archival (docs/TELEGRAM_ARCHIVAL.md). Bot API only.
    telegram_bot_token: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("EI_TELEGRAM_BOT_TOKEN", "TELEGRAM_BOT_TOKEN")
    )
    telegram_chat_id: str | None = Field(
        default=None, validation_alias=AliasChoices("EI_TELEGRAM_CHAT_ID", "CHAT_ID")
    )
    telegram_admin_ids: str = ""  # comma-separated Telegram user ids allowed to run commands
    telegram_api_base: str = "https://api.telegram.org"
    telegram_keep_daily: int = Field(default=7, ge=1)
    telegram_keep_weekly: int = Field(default=4, ge=1)
    telegram_keep_monthly: int = Field(default=12, ge=1)

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def telegram_admins(self) -> frozenset[int]:
        return frozenset(int(x) for x in self.telegram_admin_ids.split(",") if x.strip())

    @field_validator("jwt_secret")
    @classmethod
    def _jwt_secret_strength(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("EI_JWT_SECRET must be at least 32 characters")
        return value

    @model_validator(mode="after")
    def _production_requirements(self) -> Settings:
        if self.environment is Environment.PRODUCTION:
            missing = []
            if self.data_encryption_key is None:
                missing.append("EI_DATA_ENCRYPTION_KEY")
            if not self.cookie_secure:
                missing.append("EI_COOKIE_SECURE=true")
            if missing:
                raise ValueError("production requires " + ", ".join(missing))
        return self

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    return Settings()
