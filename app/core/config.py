from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_JWT_SECRET = "change-me-in-production-please-use-32-plus-chars"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Yron API"
    environment: str = "local"
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(default_factory=list)

    database_url: str = "postgresql+asyncpg://yron:yron@localhost:5432/yron"
    database_echo: bool = False

    jwt_secret: str = _DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "yron"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 30

    s3_bucket: str = "yron-media"
    s3_region: str = "us-east-1"
    # Endpoint the API uses to reach storage (e.g. http://minio:9000 inside Docker).
    # Leave empty for AWS S3.
    s3_endpoint_url: str | None = None
    # Endpoint used when signing URLs handed to clients (e.g. http://localhost:9000).
    # Falls back to s3_endpoint_url.
    s3_public_endpoint_url: str | None = None
    # Optional public/CDN base URL (R2 public bucket, CloudFront...). When set, read
    # URLs are "{base}/{key}" instead of presigned GET URLs.
    s3_public_base_url: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_presign_ttl_seconds: int = 900
    media_max_upload_bytes: int = 10 * 1024 * 1024

    default_locale: str = "en"
    supported_locales: list[str] = Field(default_factory=lambda: ["en", "de", "hr"])

    sync_pull_max_limit: int = 500

    @model_validator(mode="after")
    def _check_production_secrets(self) -> "Settings":
        if self.environment not in {"local", "test", "ci"} and (
            self.jwt_secret == _DEFAULT_JWT_SECRET or len(self.jwt_secret) < 32
        ):
            raise ValueError("JWT_SECRET must be set to a random value of 32+ characters")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
