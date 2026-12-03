from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TAXAI_", env_file=".env", extra="ignore")

    env: str = "dev"
    # App role is subject to row-level security; owner role runs migrations only.
    database_url: str = "postgresql+psycopg://taxai_app:taxai_app_dev@localhost:5433/taxai"
    owner_database_url: str = "postgresql+psycopg://taxai_owner:taxai_owner_dev@localhost:5433/taxai"
    redis_url: str = "redis://localhost:6380/0"

    # "local" stores encrypted blobs on disk (dev); "s3" for production (AWS Mumbai).
    storage_backend: str = "local"
    storage_dir: str = "storage"
    s3_endpoint: str | None = None
    s3_bucket: str = "taxai-documents"

    clamav_host: str = "localhost"
    clamav_port: int = 3310
    # In dev the scanner may be unavailable while signatures download; prod must be strict.
    clamav_required: bool = False

    # Base64 32-byte key-encryption key. Stand-in for a KMS key in production.
    master_key: str = "ZGV2LW9ubHktbWFzdGVyLWtleS0zMi1ieXRlcy0hISE="

    session_ttl_hours: int = 12
    # Local testing only: skip two-step login for everyone. Ignored when env == "prod".
    mfa_disabled: bool = False
    max_upload_mb: int = 50

    anthropic_api_key: str | None = None
    ai_model: str = "claude-opus-5-5"
    # "anthropic" for real calls, "offline" for deterministic tests without network.
    ai_provider: str = "anthropic"

    web_origin: str = "http://localhost:3000"
    jobs_inline: bool = False  # run jobs synchronously (tests / no worker)


@lru_cache
def get_settings() -> Settings:
    return Settings()
