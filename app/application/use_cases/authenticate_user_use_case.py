from app.application.ports.auth_ports import PasswordHasher, TokenProvider, UserRepository
from app.domain.entities.user import User
from app.domain.exceptions.authentication import InvalidCredentialsError
from app.domain.value_objects.email_address import normalize_email


class AuthenticateUser:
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
        user = self._users.find_by_email(normalize_email(email))
        password_is_valid = self._password_hasher.verify(
            user.password_hash if user else None, password
        )
        if user is None or not password_is_valid:
            raise InvalidCredentialsError

        token = self._tokens.issue(user.id)
        return user, token.access_token, token.expires_in
