from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL
from sqlalchemy.orm import Session, sessionmaker

from app.infrastructure.config.database import (
    DatabasePoolSettings,
    parse_database_url,
)


def create_database_engine(
    database_url: str | URL,
    *,
    pool_settings: DatabasePoolSettings | None = None,
) -> Engine:
    resolved_pool_settings = pool_settings or DatabasePoolSettings()
    return create_engine(
        parse_database_url(database_url),
        pool_pre_ping=True,
        pool_size=resolved_pool_settings.pool_size,
        max_overflow=resolved_pool_settings.max_overflow,
        pool_timeout=resolved_pool_settings.pool_timeout_seconds,
        pool_recycle=resolved_pool_settings.pool_recycle_seconds,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
