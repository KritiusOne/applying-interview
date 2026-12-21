import unittest
from datetime import UTC, datetime
from uuid import UUID

from fastapi.testclient import TestClient

from app.domain.entities.user import User
from app.domain.exceptions.authentication import DuplicateEmailError
from app.infrastructure.config.auth import AuthSettings
from app.main import create_app


class MemoryUsers:
    def __init__(self) -> None:
        self.by_email: dict[str, User] = {}
        self.force_add_collision = False

    def find_by_email(self, email: str) -> User | None:
        return self.by_email.get(email)

    def find_by_id(self, user_id: UUID) -> User | None:
        return next(
            (user for user in self.by_email.values() if user.id == user_id), None
        )

    def add(self, user: User) -> None:
        if self.force_add_collision or user.email in self.by_email:
            raise DuplicateEmailError
        self.by_email[user.email] = user


class AuthenticationApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.users = MemoryUsers()
        self.app = create_app(
            auth_settings=AuthSettings(
                jwt_signing_key="test-signing-key-that-is-at-least-32-bytes",
                access_token_ttl_seconds=900,
            ),
            user_repository=self.users,
        )
        self.client = TestClient(self.app)

    def signup(
        self,
        email: str = "Person@Example.com",
        password: str = "secure-password-123",
    ):
        return self.client.post(
            "/v1/users", json={"email": email, "password": password}
        )

    def test_signup_normalizes_email_returns_token_and_me_uses_bearer(self) -> None:
        response = self.signup()
        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertEqual(payload["token_type"], "bearer")
        self.assertEqual(payload["expires_in"], 900)
        self.assertTrue(payload["access_token"])

        user = self.users.find_by_email("person@example.com")
        self.assertIsNotNone(user)
        assert user is not None
        self.assertNotEqual(user.password_hash, "secure-password-123")
        self.assertTrue(user.password_hash.startswith("$argon2id$"))

        me = self.client.get(
            "/v1/users/me",
            headers={"Authorization": f"Bearer {payload['access_token']}"},
        )
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["email"], "person@example.com")
        self.assertNotIn("password_hash", me.json())

    def test_signup_reports_duplicate_and_handles_insert_race(self) -> None:
        self.assertEqual(self.signup().status_code, 201)
        duplicate = self.signup("PERSON@example.COM")
        self.assertEqual(duplicate.status_code, 409)

        self.users.force_add_collision = True
        collision = self.signup("race@example.com")
        self.assertEqual(collision.status_code, 409)
        self.assertNotIn("secure-password-123", collision.text)

    def test_login_valid_credentials_return_bearer_token(self) -> None:
        self.assertEqual(self.signup().status_code, 201)
        login = self.client.post(
            "/v1/sessions",
            json={
                "email": " PERSON@example.com ",
                "password": "secure-password-123",
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.json()["token_type"], "bearer")
        self.assertTrue(login.json()["access_token"])

    def test_login_errors_are_indistinguishable_for_unknown_and_wrong_password(self) -> None:
        self.assertEqual(self.signup().status_code, 201)
        unknown = self.client.post(
            "/v1/sessions",
            json={"email": "missing@example.com", "password": "secure-password-123"},
        )
        wrong_password = self.client.post(
            "/v1/sessions",
            json={"email": "person@example.com", "password": "wrong-password-123"},
        )
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(unknown.status_code, wrong_password.status_code)
        self.assertEqual(unknown.json(), wrong_password.json())
        self.assertIn("WWW-Authenticate", unknown.headers)

    def test_me_requires_valid_bearer_token(self) -> None:
        self.assertEqual(self.client.get("/v1/users/me").status_code, 401)
        invalid = self.client.get(
            "/v1/users/me", headers={"Authorization": "Bearer not-a-jwt"}
        )
        self.assertEqual(invalid.status_code, 401)

    def test_validation_errors_do_not_echo_password(self) -> None:
        secret = "not-echo"
        response = self.client.post(
            "/v1/users",
            json={"email": "valid@example.com", "password": secret},
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(secret, response.text)

    def test_unconfigured_dependencies_fail_closed(self) -> None:
        unconfigured = TestClient(create_app())
        response = unconfigured.post(
            "/v1/users",
            json={"email": "person@example.com", "password": "secure-password-123"},
        )
        self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
