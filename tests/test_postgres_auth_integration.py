import unittest
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.infrastructure.config.auth import AuthSettings
from app.infrastructure.config.config import settings
from app.infrastructure.config.database import parse_database_url
from app.infrastructure.persistence.models import UserModel
from app.main import create_app

_TEST_DATABASE_URL = settings.postgres_test_database_url


@unittest.skipUnless(
    _TEST_DATABASE_URL,
    "Set POSTGRES_TEST_DATABASE_URL to an isolated database ending in _test.",
)
class PostgreSQLAuthIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        assert _TEST_DATABASE_URL is not None
        cls.database_url = parse_database_url(_TEST_DATABASE_URL.get_secret_value())
        if not cls.database_url.database or not cls.database_url.database.endswith(
            "_test"
        ):
            raise RuntimeError(
                "POSTGRES_TEST_DATABASE_URL must target a database ending in _test."
            )

        alembic_config = Config("alembic.ini")
        alembic_config.attributes["database_url"] = cls.database_url
        command.upgrade(alembic_config, "head")

        cls.app = create_app(
            auth_settings=AuthSettings(
                jwt_signing_key="integration-test-signing-key-at-least-32-bytes",
            ),
            database_url=cls.database_url,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.app.state.engine.dispose()

    def test_signup_login_and_current_user_use_postgresql(self) -> None:
        email = f"db-test-{uuid4().hex}@example.com"
        password = "integration-test-password-123"

        try:
            with TestClient(self.app) as client:
                signup = client.post(
                    "/v1/users",
                    json={"email": email, "password": password},
                )
                self.assertEqual(signup.status_code, 201, signup.text)
                access_token = signup.json()["access_token"]

                login = client.post(
                    "/v1/sessions",
                    json={"email": email, "password": password},
                )
                self.assertEqual(login.status_code, 200, login.text)

                current_user = client.get(
                    "/v1/users/me",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                self.assertEqual(current_user.status_code, 200, current_user.text)
                self.assertEqual(current_user.json()["email"], email)
                self.assertNotIn("password_hash", current_user.json())
        finally:
            with self.app.state.session_factory() as session:
                session.execute(delete(UserModel).where(UserModel.email == email))
                session.commit()


if __name__ == "__main__":
    unittest.main()
