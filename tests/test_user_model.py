import unittest

from sqlalchemy import Index
from sqlalchemy.dialects import postgresql

from app.infrastructure.persistence.models import UserModel


class UserModelTests(unittest.TestCase):
    def test_email_has_case_insensitive_unique_database_index(self) -> None:
        indexes = {
            index.name: index
            for index in UserModel.__table__.indexes
            if isinstance(index, Index)
        }
        email_index = indexes["uq_users_email_ci"]
        self.assertTrue(email_index.unique)
        expression = str(
            email_index.expressions[0].compile(dialect=postgresql.dialect())
        )
        self.assertEqual(expression, "lower(email)")

    def test_user_persists_only_password_hash(self) -> None:
        self.assertIn("password_hash", UserModel.__table__.columns)
        self.assertNotIn("password", UserModel.__table__.columns)


if __name__ == "__main__":
    unittest.main()
