from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

from app.infrastructure.config.database import parse_database_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        case_sensitive=False,
        env_ignore_empty=True,
        env_file=".env",
        env_file_encoding="utf-8",
    )

    database_url: SecretStr | None = None
    jwt_signing_key: SecretStr | None = None
    access_token_ttl_seconds: int = Field(default=900, ge=1, le=86_400)
    reservation_ttl_seconds: int = Field(default=600, ge=1, le=86_400)
    max_seats_per_reservation: int = Field(default=6, ge=1, le=6)
    postgres_test_database_url: SecretStr | None = None

    @field_validator("database_url", "postgres_test_database_url")
    @classmethod
    def validate_database_urls(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            parse_database_url(value.get_secret_value())
        return value

    @field_validator("jwt_signing_key")
    @classmethod
    def validate_jwt_signing_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value().encode("utf-8")) < 32:
            raise ValueError("JWT signing keys must contain at least 32 bytes.")
        return value

    def require_database_url(self) -> URL:
        if self.database_url is None:
            raise RuntimeError("DATABASE_URL must be configured.")
        return parse_database_url(self.database_url.get_secret_value())


settings = Settings()