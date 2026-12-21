from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AuthSettings:
    jwt_signing_key: str
    access_token_ttl_seconds: int = 900

    def __post_init__(self) -> None:
        if (
            not isinstance(self.jwt_signing_key, str)
            or len(self.jwt_signing_key.encode("utf-8")) < 32
        ):
            raise ValueError("JWT signing keys must contain at least 32 bytes")
        if (
            isinstance(self.access_token_ttl_seconds, bool)
            or not isinstance(self.access_token_ttl_seconds, int)
            or not 1 <= self.access_token_ttl_seconds <= 86_400
        ):
            raise ValueError("Access token TTL must be between 1 and 86400 seconds")
