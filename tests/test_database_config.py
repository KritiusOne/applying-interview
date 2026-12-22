from contextlib import chdir
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.infrastructure.config.config import Settings
from app.infrastructure.config.database import parse_database_url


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


if __name__ == "__main__":
    unittest.main()
