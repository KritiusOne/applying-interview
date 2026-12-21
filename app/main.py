from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mangum import Mangum

from app.application.ports.auth import UserRepository
from app.infrastructure.config.auth import AuthSettings
from app.infrastructure.security.passwords import Argon2PasswordHasher
from app.infrastructure.security.tokens import JwtTokenProvider
from app.presentation.routers.auth import router as auth_router


def create_app(
    *,
    auth_settings: AuthSettings | None = None,
    user_repository: UserRepository | None = None,
) -> FastAPI:
    application = FastAPI(title="Ticket Reservations API", version="1.0.0")
    application.state.auth_settings = auth_settings
    application.state.token_provider = (
        JwtTokenProvider(auth_settings) if auth_settings is not None else None
    )
    application.state.user_repository = user_repository
    application.state.password_hasher = Argon2PasswordHasher()

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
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


app = create_app()
handler = Mangum(app)
