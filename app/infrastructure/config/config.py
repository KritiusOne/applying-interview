from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

from app.infrastructure.config.database import (
    DatabasePoolSettings,
    parse_database_url,
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        case_sensitive=False,
        env_ignore_empty=True,
        env_file=".env",
        env_file_encoding="utf-8",
    )

    database_url: SecretStr | None = None
    jwt_signing_key: SecretStr | None = None
    docs_enabled: bool = True
    database_pool_size: int = Field(default=5, ge=1, le=20)
    database_pool_max_overflow: int = Field(default=10, ge=0, le=20)
    database_pool_timeout_seconds: int = Field(default=30, ge=1, le=300)
    database_pool_recycle_seconds: int = Field(
        default=300, ge=1, le=86_400
    )
    access_token_ttl_seconds: int = Field(default=900, ge=1, le=86_400)
    reservation_ttl_seconds: int = Field(default=600, ge=1, le=86_400)
    max_seats_per_reservation: int = Field(default=6, ge=1, le=6)
    reservation_expiration_enabled: bool = False
    reservation_expiration_interval_seconds: int = Field(
        default=60, ge=1, le=86_400
    )
    reservation_expiration_batch_size: int = Field(
        default=1_000, ge=1, le=10_000
    )
    reservation_expiration_max_batches: int = Field(
        default=10, ge=1, le=1_000
    )
    reservation_expiration_max_run_seconds: int | None = Field(
        default=None, ge=1, le=86_400
    )
    postgres_test_database_url: SecretStr | None = None

    @field_validator("reservation_expiration_enabled", mode="before")
    @classmethod
    def validate_explicit_expiration_enabled(cls, value: object) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized == "true":
                return True
            if normalized == "false":
                return False
        raise ValueError(
            "RESERVATION_EXPIRATION_ENABLED must be explicitly true or false."
        )

    @field_validator("reservation_expiration_interval_seconds")
    @classmethod
    def validate_expiration_interval(cls, value: int) -> int:
        if value > 60 and value % 60 != 0:
            raise ValueError(
                "RESERVATION_EXPIRATION_INTERVAL_SECONDS above 60 must be "
                "a multiple of 60."
            )
        return value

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

    def database_pool_settings(self) -> DatabasePoolSettings:
        return DatabasePoolSettings(
            pool_size=self.database_pool_size,
            max_overflow=self.database_pool_max_overflow,
            pool_timeout_seconds=self.database_pool_timeout_seconds,
            pool_recycle_seconds=self.database_pool_recycle_seconds,
        )


settings = Settings()