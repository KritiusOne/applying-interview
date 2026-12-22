from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mangum import Mangum
from sqlalchemy.engine import Engine, URL

from app.application.ports.auth import UserRepository
from app.infrastructure.config.auth import AuthSettings
from app.infrastructure.config.config import settings
from app.infrastructure.persistence.database import (
    create_database_engine,
    create_session_factory,
)
from app.infrastructure.security.passwords import Argon2PasswordHasher
from app.infrastructure.security.tokens import JwtTokenProvider
from app.presentation.routers.auth import router as auth_router


def create_app(
    *,
    auth_settings: AuthSettings | None = None,
    user_repository: UserRepository | None = None,
    database_url: str | URL | None = None,
) -> FastAPI:
    if user_repository is not None and database_url is not None:
        raise ValueError("Provide either user_repository or database_url, not both.")

    engine: Engine | None = (
        create_database_engine(database_url) if database_url is not None else None
    )
    application = FastAPI(title="Ticket Reservations API", version="1.0.0")
    application.state.auth_settings = auth_settings
    application.state.token_provider = (
        JwtTokenProvider(auth_settings) if auth_settings is not None else None
    )
    application.state.user_repository = user_repository
    application.state.engine = engine
    application.state.session_factory = (
        create_session_factory(engine) if engine is not None else None
    )
    application.state.password_hasher = Argon2PasswordHasher()

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    application.include_router(auth_router, prefix="/v1")
    return application


def _configured_auth_settings() -> AuthSettings | None:
    if settings.jwt_signing_key is None:
        return None

    return AuthSettings(
        jwt_signing_key=settings.jwt_signing_key.get_secret_value(),
        access_token_ttl_seconds=settings.access_token_ttl_seconds,
    )


app = create_app(
    auth_settings=_configured_auth_settings(),
    database_url=(
        settings.database_url.get_secret_value()
        if settings.database_url is not None
        else None
    ),
)
handler = Mangum(app)
