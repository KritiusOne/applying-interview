from contextlib import chdir
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.infrastructure.config.config import Settings
from app.infrastructure.config.database import (
    DatabasePoolSettings,
    parse_database_url,
)
from app.infrastructure.persistence.database import create_database_engine


class DatabaseConfigTests(unittest.TestCase):
    def test_parse_database_url_accepts_psycopg_postgresql_urls(self) -> None:
        url = parse_database_url(
            "postgresql+psycopg://ticketing:secret@localhost:5432/ticketing_dev"
        )
        self.assertEqual(url.drivername, "postgresql+psycopg")
        self.assertEqual(url.database, "ticketing_dev")

    def test_parse_database_url_rejects_other_drivers_and_missing_database(self) -> None:
        with self.assertRaisesRegex(ValueError, "postgresql\\+psycopg"):
            parse_database_url("sqlite:///ticketing.db")
        with self.assertRaisesRegex(ValueError, "database name"):
            parse_database_url("postgresql+psycopg://ticketing@localhost")

    def test_settings_load_database_url_and_ttl_from_environment(self) -> None:
        with patch.dict(
            os.environ,
            {
                "DATABASE_URL": (
                    "postgresql+psycopg://ticketing:secret@localhost:5432/ticketing_dev"
                ),
                "ACCESS_TOKEN_TTL_SECONDS": "600",
                "JWT_SIGNING_KEY": "integration-signing-key-that-is-at-least-32-bytes",
                "POSTGRES_TEST_DATABASE_URL": (
                    "postgresql+psycopg://ticketing:secret@localhost:5432/ticketing_test"
                ),
            },
            clear=True,
        ):
            settings = Settings()

        assert settings.database_url is not None
        assert settings.jwt_signing_key is not None
        assert settings.postgres_test_database_url is not None
        self.assertEqual(
            settings.database_url.get_secret_value(),
            "postgresql+psycopg://ticketing:secret@localhost:5432/ticketing_dev",
        )
        self.assertEqual(settings.access_token_ttl_seconds, 600)
        self.assertEqual(
            settings.jwt_signing_key.get_secret_value(),
            "integration-signing-key-that-is-at-least-32-bytes",
        )
        self.assertEqual(
            settings.postgres_test_database_url.get_secret_value(),
            "postgresql+psycopg://ticketing:secret@localhost:5432/ticketing_test",
        )
        self.assertNotIn("secret", repr(settings))

    def test_settings_load_dotenv_file_from_working_directory(self) -> None:
        with TemporaryDirectory() as directory:
            Path(directory, ".env").write_text(
                "DATABASE_URL=postgresql+psycopg://ticketing:secret@localhost:5432/ticketing_dev\n"
                "JWT_SIGNING_KEY=dotenv-signing-key-that-is-at-least-32-bytes\n"
                "ACCESS_TOKEN_TTL_SECONDS=600\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True), chdir(directory):
                settings = Settings()

        assert settings.database_url is not None
        assert settings.jwt_signing_key is not None
        self.assertEqual(
            settings.database_url.get_secret_value().split("/")[-1], "ticketing_dev"
        )
        self.assertEqual(settings.access_token_ttl_seconds, 600)

    def test_settings_requires_database_url_when_requested(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings(_env_file=None)
            with self.assertRaisesRegex(RuntimeError, "DATABASE_URL"):
                settings.require_database_url()

    def test_settings_expose_explicit_database_pool_defaults(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings(_env_file=None)

        pool_settings = settings.database_pool_settings()
        self.assertEqual(pool_settings.pool_size, 5)
        self.assertEqual(pool_settings.max_overflow, 10)
        self.assertEqual(pool_settings.pool_timeout_seconds, 30)
        self.assertEqual(pool_settings.pool_recycle_seconds, 300)

    def test_settings_load_database_pool_and_docs_from_environment(self) -> None:
        with patch.dict(
            os.environ,
            {
                "DATABASE_POOL_SIZE": "2",
                "DATABASE_POOL_MAX_OVERFLOW": "1",
                "DATABASE_POOL_TIMEOUT_SECONDS": "5",
                "DATABASE_POOL_RECYCLE_SECONDS": "120",
                "DOCS_ENABLED": "false",
            },
            clear=True,
        ):
            settings = Settings(_env_file=None)

        pool_settings = settings.database_pool_settings()
        self.assertEqual(pool_settings.pool_size, 2)
        self.assertEqual(pool_settings.max_overflow, 1)
        self.assertEqual(pool_settings.pool_timeout_seconds, 5)
        self.assertEqual(pool_settings.pool_recycle_seconds, 120)
        self.assertFalse(settings.docs_enabled)

    def test_settings_reject_invalid_database_pool_values(self) -> None:
        with self.assertRaisesRegex(ValueError, "Database pool size"):
            DatabasePoolSettings(pool_size=0)
        with self.assertRaisesRegex(ValueError, "Database pool max overflow"):
            DatabasePoolSettings(max_overflow=-1)
        with self.assertRaisesRegex(ValueError, "Database pool timeout"):
            DatabasePoolSettings(pool_timeout_seconds=0)
        with self.assertRaisesRegex(ValueError, "Database pool recycle"):
            DatabasePoolSettings(pool_recycle_seconds=0)
        with self.assertRaises(ValueError):
            Settings(_env_file=None, database_pool_size=0)
        with self.assertRaises(ValueError):
            Settings(_env_file=None, database_pool_max_overflow=-1)

    def test_create_database_engine_applies_explicit_pool_settings(self) -> None:
        engine = create_database_engine(
            "postgresql+psycopg://ticketing:secret@localhost:5432/ticketing_dev",
            pool_settings=DatabasePoolSettings(
                pool_size=2,
                max_overflow=1,
                pool_timeout_seconds=5,
                pool_recycle_seconds=120,
            ),
        )
        try:
            self.assertEqual(engine.pool.size(), 2)
            self.assertEqual(engine.pool._max_overflow, 1)
            self.assertEqual(engine.pool._timeout, 5)
            self.assertEqual(engine.pool._recycle, 120)
        finally:
            engine.dispose()

    def test_create_database_engine_defaults_to_explicit_local_pool(self) -> None:
        engine = create_database_engine(
            "postgresql+psycopg://ticketing:secret@localhost:5432/ticketing_dev"
        )
        try:
            self.assertEqual(engine.pool.size(), 5)
            self.assertEqual(engine.pool._max_overflow, 10)
            self.assertEqual(engine.pool._timeout, 30)
            self.assertEqual(engine.pool._recycle, 300)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
