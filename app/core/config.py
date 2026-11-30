from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_JWT_SECRET = "change-me-in-production-please-use-32-plus-chars"

# Matches the app flavors (dev / staging / prod) plus test and CI runs.
Environment = Literal["dev", "staging", "prod", "test", "ci"]
DEPLOYED_ENVIRONMENTS = {"staging", "prod"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Yron API"
    environment: Environment = "dev"
    api_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(default_factory=list)
    # Swagger UI / ReDoc / openapi.json. Defaults to off in prod.
    docs_enabled: bool | None = None
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://yron:yron@localhost:5432/yron"
    database_echo: bool = False

    jwt_secret: str = _DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "yron"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 30

    # Password reset / email verification
    password_reset_ttl_minutes: int = 60
    email_verification_ttl_hours: int = 48
    # Base for links in emails, e.g. an https universal/app link or a custom scheme.
    # Emails contain "{base}/reset-password?token=..." and "{base}/verify-email?token=...".
    email_link_base_url: str = "yron-dev://auth"

    # Outgoing email: "console" logs messages (dev), "smtp" sends them (staging/prod).
    email_backend: Literal["console", "smtp"] = "console"
    email_from: str = "Yron <no-reply@yron.app>"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_timeout_seconds: float = 10.0

    # Social sign-in: accepted audiences (OAuth client IDs). Empty = provider disabled.
    # Google: iOS, Android and web client IDs. Apple: bundle IDs and/or Services ID.
    google_client_ids: list[str] = Field(default_factory=list)
    apple_client_ids: list[str] = Field(default_factory=list)
    google_jwks_url: str = "https://www.googleapis.com/oauth2/v3/certs"
    apple_jwks_url: str = "https://appleid.apple.com/auth/keys"
    jwks_cache_seconds: int = 3600

    # Rate limiting of auth endpoints. "memory" is per process (dev/tests);
    # "database" is shared across instances (staging/prod).
    rate_limit_enabled: bool = True
    rate_limit_backend: Literal["memory", "database"] = "memory"
    rate_limit_login: str = "10/minute"
    rate_limit_login_ip: str = "30/minute"
    rate_limit_register: str = "10/hour"
    rate_limit_refresh: str = "60/minute"
    rate_limit_oauth: str = "30/minute"
    rate_limit_email: str = "5/hour"
    rate_limit_email_ip: str = "20/hour"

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

    @property
    def is_deployed(self) -> bool:
        return self.environment in DEPLOYED_ENVIRONMENTS

    @property
    def show_docs(self) -> bool:
        return self.docs_enabled if self.docs_enabled is not None else self.environment != "prod"

    @model_validator(mode="after")
    def _check_deployed_settings(self) -> "Settings":
        if not self.is_deployed:
            return self
        problems = []
        if self.jwt_secret == _DEFAULT_JWT_SECRET or len(self.jwt_secret) < 32:
            problems.append("JWT_SECRET must be a random value of 32+ characters")
        if self.email_backend != "smtp" or not self.smtp_host:
            problems.append("EMAIL_BACKEND=smtp and SMTP_HOST are required")
        if self.rate_limit_backend != "database":
            problems.append("RATE_LIMIT_BACKEND=database is required (shared across instances)")
        if problems:
            raise ValueError(f"Invalid {self.environment} configuration: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
