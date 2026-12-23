from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from mangum import Mangum
from sqlalchemy.engine import Engine, URL

from app.application.exceptions import (
    IdempotencyConflictError,
    ServiceUnavailableError,
)
from app.application.ports.auth_ports import UserRepository
from app.application.ports.reservation_ports import ReservationUnitOfWorkFactory
from app.domain.exceptions.authentication import (
    AuthenticationRequiredError,
    InvalidAccessTokenError,
)
from app.domain.exceptions.reservation import (
    EventNotFoundError,
    InvalidIdempotencyKeyError,
    InvalidReservationRequestError,
    ReservationExpiredError,
    ReservationNotActiveError,
    ReservationNotFoundError,
    SeatNotFoundError,
    SeatOutsideEventStadiumError,
    SeatUnavailableError,
)
from app.infrastructure.config.auth import AuthSettings
from app.infrastructure.config.config import settings
from app.infrastructure.config.database import DatabasePoolSettings
from app.infrastructure.config.reservation import ReservationSettings
from app.infrastructure.persistence.database import (
    create_database_engine,
    create_session_factory,
)
from app.infrastructure.persistence.reservation_unit_of_work import (
    SqlAlchemyReservationUnitOfWorkFactory,
)
from app.infrastructure.security.argon2_password_hasher import Argon2PasswordHasher
from app.infrastructure.security.jwt_token_provider import JwtTokenProvider
from app.presentation.routers.auth_router import router as auth_router
from app.presentation.routers.purchases_router import router as purchases_router
from app.presentation.routers.reservations_router import router as reservations_router

_STANDARDIZED_PATH_PREFIXES = ("/v1/reservations", "/v1/purchases")


def _uses_standard_envelope(request: Request) -> bool:
    return any(
        request.url.path.startswith(prefix)
        for prefix in _STANDARDIZED_PATH_PREFIXES
    )


def _envelope_error_response(
    status_code: int,
    *,
    code: str,
    message: str,
    details: list[dict[str, object]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    data: dict[str, object] = {"code": code, "message": message}
    if details is not None:
        data["details"] = details
    return JSONResponse(
        status_code=status_code,
        content={"status": "error", "data": data},
        headers=headers,
    )


def _register_error_handler(
    application: FastAPI,
    exception_class: type[Exception],
    *,
    status_code: int,
    code: str,
    message: str,
    headers: dict[str, str] | None = None,
) -> None:
    async def handler(_: Request, __: Exception) -> JSONResponse:
        return _envelope_error_response(
            status_code,
            code=code,
            message=message,
            headers=headers,
        )

    application.add_exception_handler(exception_class, handler)


def create_app(
    *,
    auth_settings: AuthSettings | None = None,
    user_repository: UserRepository | None = None,
    database_url: str | URL | None = None,
    database_pool_settings: DatabasePoolSettings | None = None,
    reservation_settings: ReservationSettings | None = None,
    reservation_unit_of_work_factory: ReservationUnitOfWorkFactory | None = None,
    docs_enabled: bool = True,
) -> FastAPI:
    if user_repository is not None and database_url is not None:
        raise ValueError("Provide either user_repository or database_url, not both.")

    engine: Engine | None = (
        create_database_engine(
            database_url,
            pool_settings=database_pool_settings,
        )
        if database_url is not None
        else None
    )
    session_factory = (
        create_session_factory(engine) if engine is not None else None
    )
    application = FastAPI(
        title="Ticket Reservations API",
        version="1.0.0",
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    application.state.auth_settings = auth_settings
    application.state.token_provider = (
        JwtTokenProvider(auth_settings) if auth_settings is not None else None
    )
    application.state.user_repository = user_repository
    application.state.engine = engine
    application.state.session_factory = session_factory
    application.state.password_hasher = Argon2PasswordHasher()
    application.state.reservation_settings = (
        reservation_settings or ReservationSettings()
    )
    if reservation_unit_of_work_factory is None and session_factory is not None:
        reservation_unit_of_work_factory = SqlAlchemyReservationUnitOfWorkFactory(
            session_factory
        )
    application.state.reservation_unit_of_work_factory = (
        reservation_unit_of_work_factory
    )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
            for error in exc.errors()
        ]
        if _uses_standard_envelope(request):
            return _envelope_error_response(
                422,
                code="validation_error",
                message="Request validation failed.",
                details=errors,
            )
        return JSONResponse(status_code=422, content={"detail": errors})

    @application.exception_handler(ServiceUnavailableError)
    async def service_unavailable_handler(
        _: Request, exc: ServiceUnavailableError
    ) -> JSONResponse:
        return _envelope_error_response(
            503,
            code="service_unavailable",
            message=str(exc) or "Service unavailable.",
        )

    @application.exception_handler(InvalidReservationRequestError)
    async def invalid_reservation_request_handler(
        _: Request, exc: InvalidReservationRequestError
    ) -> JSONResponse:
        return _envelope_error_response(
            422,
            code="invalid_reservation_request",
            message=str(exc),
        )

    _register_error_handler(
        application,
        AuthenticationRequiredError,
        status_code=401,
        code="authentication_required",
        message="Authentication is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    _register_error_handler(
        application,
        InvalidAccessTokenError,
        status_code=401,
        code="invalid_token",
        message="Invalid or expired access token.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    _register_error_handler(
        application,
        InvalidIdempotencyKeyError,
        status_code=422,
        code="invalid_idempotency_key",
        message="Idempotency-Key must not be blank.",
    )
    _register_error_handler(
        application,
        EventNotFoundError,
        status_code=404,
        code="event_not_found",
        message="Event not found.",
    )
    _register_error_handler(
        application,
        SeatNotFoundError,
        status_code=404,
        code="seat_not_found",
        message="One or more seats were not found.",
    )
    _register_error_handler(
        application,
        SeatOutsideEventStadiumError,
        status_code=422,
        code="seat_event_mismatch",
        message="All seats must belong to the event stadium.",
    )
    _register_error_handler(
        application,
        SeatUnavailableError,
        status_code=409,
        code="seat_unavailable",
        message="One or more requested seats are not available.",
    )
    _register_error_handler(
        application,
        ReservationNotFoundError,
        status_code=404,
        code="reservation_not_found",
        message="Reservation not found.",
    )
    _register_error_handler(
        application,
        ReservationExpiredError,
        status_code=409,
        code="reservation_expired",
        message="Reservation has expired.",
    )
    _register_error_handler(
        application,
        ReservationNotActiveError,
        status_code=409,
        code="reservation_not_active",
        message="Reservation is no longer active.",
    )
    _register_error_handler(
        application,
        IdempotencyConflictError,
        status_code=409,
        code="idempotency_conflict",
        message="Idempotency-Key was already used with a different request.",
    )

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    application.include_router(auth_router, prefix="/v1")
    application.include_router(reservations_router, prefix="/v1")
    application.include_router(purchases_router, prefix="/v1")
    return application


def _configured_auth_settings() -> AuthSettings | None:
    if settings.jwt_signing_key is None:
        return None

    return AuthSettings(
        jwt_signing_key=settings.jwt_signing_key.get_secret_value(),
        access_token_ttl_seconds=settings.access_token_ttl_seconds,
    )


def _configured_reservation_settings() -> ReservationSettings:
    return ReservationSettings(
        ttl_seconds=settings.reservation_ttl_seconds,
        max_seats_per_reservation=settings.max_seats_per_reservation,
    )


app = create_app(
    auth_settings=_configured_auth_settings(),
    database_url=(
        settings.database_url.get_secret_value()
        if settings.database_url is not None
        else None
    ),
    database_pool_settings=settings.database_pool_settings(),
    reservation_settings=_configured_reservation_settings(),
    docs_enabled=settings.docs_enabled,
)
handler = Mangum(app)
