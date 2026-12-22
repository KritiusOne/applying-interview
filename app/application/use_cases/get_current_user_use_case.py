from uuid import UUID

from app.application.ports.auth_ports import TokenProvider, UserRepository
from app.domain.entities.user import User
from app.domain.exceptions.authentication import InvalidTokenError


class GetCurrentUser:
    def __init__(self, users: UserRepository, tokens: TokenProvider) -> None:
        self._users = users
        self._tokens = tokens

    def execute(self, token: str) -> User:
        user_id: UUID = self._tokens.subject(token)
        user = self._users.find_by_id(user_id)
        if user is None:
            raise InvalidTokenError
        return user
