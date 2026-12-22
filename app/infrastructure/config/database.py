from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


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
