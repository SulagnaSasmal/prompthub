from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_KEY_LENGTH = 32
# Values that have been published in this repository, so anyone can know them.
PUBLISHED_SECRET_PREFIXES = ("dev-secret", "change-me", "changeme")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://prompthub:prompthub@localhost:5432/prompthub"
    # No default on purpose: anyone who knows this key can sign in as any user.
    secret_key: str
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 480
    cors_origins: str = "http://localhost:3000"
    github_token: str | None = None
    # Private repositories that users may read through GITHUB_TOKEN, as owner/name, comma-separated.
    github_private_repos: str = ""
    jira_base_url: str | None = None
    jira_email: str | None = None
    jira_api_token: str | None = None
    # Internal hosts that model providers and webhooks may call, comma-separated.
    allowed_internal_hosts: str = ""
    # Local demos only: returns the reset token in the response instead of sending it by email.
    expose_reset_token: bool = False
    auth_rate_limit_per_minute: int = 10
    # How many proxies in front of the API append to X-Forwarded-For. 0 ignores that header.
    trusted_proxy_hops: int = 0
    max_request_bytes: int = 2_000_000

    @field_validator("secret_key")
    @classmethod
    def _secret_key_is_private(cls, value: str) -> str:
        if len(value) < MIN_SECRET_KEY_LENGTH or value.lower().startswith(PUBLISHED_SECRET_PREFIXES):
            raise ValueError(
                "SECRET_KEY must be your own random value of at least 32 characters. "
                'Create one with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
            )
        return value

    @field_validator("cors_origins")
    @classmethod
    def _cors_origins_are_named(cls, value: str) -> str:
        if "*" in value:
            raise ValueError("CORS_ORIGINS must list exact web addresses, not *")
        return value


def split_list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


settings = Settings()
