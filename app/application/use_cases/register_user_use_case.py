from datetime import UTC, datetime
from uuid import uuid4

from app.application.ports.auth_ports import PasswordHasher, TokenProvider, UserRepository
from app.domain.entities.user import User
from app.domain.exceptions.authentication import DuplicateEmailError
from app.domain.value_objects.email_address import normalize_email


class RegisterUser:
    def __init__(
        self,
        users: UserRepository,
        password_hasher: PasswordHasher,
        tokens: TokenProvider,
    ) -> None:
        self._users = users
        self._password_hasher = password_hasher
        self._tokens = tokens

    def execute(self, email: str, password: str) -> tuple[User, str, int]:
        normalized_email = normalize_email(email)
        if self._users.find_by_email(normalized_email) is not None:
            raise DuplicateEmailError

        user = User(
            id=uuid4(),
            email=normalized_email,
            password_hash=self._password_hasher.hash(password),
            created_at=datetime.now(UTC),
        )
        # The database unique index is authoritative if another signup wins
        # between the lookup above and the insert.
        self._users.add(user)
        token = self._tokens.issue(user.id)
        return user, token.access_token, token.expires_in
