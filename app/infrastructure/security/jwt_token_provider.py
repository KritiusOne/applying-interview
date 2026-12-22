from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from jwt.exceptions import InvalidTokenError as JwtInvalidTokenError

from app.application.ports.auth_ports import IssuedToken
from app.domain.exceptions.authentication import InvalidTokenError
from app.infrastructure.config.auth import AuthSettings


class JwtTokenProvider:
    _algorithm = "HS256"

    def __init__(self, settings: AuthSettings) -> None:
        self._settings = settings

    def issue(self, user_id: UUID) -> IssuedToken:
        now = datetime.now(UTC)
        expires_at = now + timedelta(
            seconds=self._settings.access_token_ttl_seconds
        )
        encoded = jwt.encode(
            {"sub": str(user_id), "iat": now, "exp": expires_at},
            self._settings.jwt_signing_key,
            algorithm=self._algorithm,
        )
        return IssuedToken(encoded, self._settings.access_token_ttl_seconds)

    def subject(self, token: str) -> UUID:
        try:
            claims = jwt.decode(
                token,
                self._settings.jwt_signing_key,
                algorithms=[self._algorithm],
                options={"require": ["sub", "iat", "exp"]},
            )
            return UUID(claims["sub"])
        except (JwtInvalidTokenError, TypeError, ValueError, KeyError) as exc:
            raise InvalidTokenError from exc
