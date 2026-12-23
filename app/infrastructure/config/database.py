from dataclasses import dataclass

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


@dataclass(frozen=True, slots=True)
class DatabasePoolSettings:
    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout_seconds: int = 30
    pool_recycle_seconds: int = 300

    def __post_init__(self) -> None:
        _validate_integer(
            self.pool_size,
            name="Database pool size",
            minimum=1,
            maximum=20,
        )
        _validate_integer(
            self.max_overflow,
            name="Database pool max overflow",
            minimum=0,
            maximum=20,
        )
        _validate_integer(
            self.pool_timeout_seconds,
            name="Database pool timeout seconds",
            minimum=1,
            maximum=300,
        )
        _validate_integer(
            self.pool_recycle_seconds,
            name="Database pool recycle seconds",
            minimum=1,
            maximum=86_400,
        )


def _validate_integer(
    value: object,
    *,
    name: str,
    minimum: int,
    maximum: int,
) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not minimum <= value <= maximum
    ):
        raise ValueError(f"{name} must be between {minimum} and {maximum}.")


def parse_database_url(value: str | URL) -> URL:
    if isinstance(value, URL):
        url = value
    else:
        try:
            url = make_url(value)
        except ArgumentError:
            raise ValueError("DATABASE_URL must be a valid SQLAlchemy URL.") from None

    if url.drivername != "postgresql+psycopg":
        raise ValueError("DATABASE_URL must use the postgresql+psycopg driver.")
    if not url.database:
        raise ValueError("DATABASE_URL must include a database name.")
    return url
