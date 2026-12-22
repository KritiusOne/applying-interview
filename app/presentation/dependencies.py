from collections.abc import Generator
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session, sessionmaker

from app.application.exceptions import ServiceUnavailableError
from app.application.ports.auth_ports import PasswordHasher, TokenProvider, UserRepository
from app.application.ports.reservation_ports import ReservationUnitOfWorkFactory
from app.application.use_cases.authenticate_user_use_case import AuthenticateUser
from app.application.use_cases.confirm_reservation_use_case import ConfirmReservation
from app.application.use_cases.create_reservation_use_case import CreateReservation
from app.application.use_cases.get_current_user_use_case import GetCurrentUser
from app.application.use_cases.list_purchases_use_case import ListPurchases
from app.application.use_cases.register_user_use_case import RegisterUser
from app.domain.entities.user import User
from app.domain.exceptions.authentication import (
    AuthenticationRequiredError,
    InvalidAccessTokenError,
    InvalidTokenError,
)
from app.domain.exceptions.reservation import InvalidIdempotencyKeyError
from app.infrastructure.config.reservation import ReservationSettings
from app.infrastructure.persistence.reservation_unit_of_work import (
    SqlAlchemyReservationUnitOfWorkFactory,
)
from app.infrastructure.persistence.user_repository import SqlAlchemyUserRepository

bearer_scheme = HTTPBearer(auto_error=False)


def get_user_repository(request: Request) -> Generator[UserRepository, None, None]:
    repository = request.app.state.user_repository
    if repository is not None:
        yield repository
        return

    session_factory: sessionmaker[Session] | None = request.app.state.session_factory
    if session_factory is None:
        raise ServiceUnavailableError("Authentication persistence is not configured.")
    with session_factory() as session:
        yield SqlAlchemyUserRepository(session)


def get_password_hasher(request: Request) -> PasswordHasher:
    return request.app.state.password_hasher


def get_token_provider(request: Request) -> TokenProvider:
    provider = request.app.state.token_provider
    if provider is None:
        raise ServiceUnavailableError("Authentication signing is not configured.")
    return provider


def get_register_user(
    users: UserRepository = Depends(get_user_repository),
    hasher: PasswordHasher = Depends(get_password_hasher),
    tokens: TokenProvider = Depends(get_token_provider),
) -> RegisterUser:
    return RegisterUser(users, hasher, tokens)


def get_authenticate_user(
    users: UserRepository = Depends(get_user_repository),
    hasher: PasswordHasher = Depends(get_password_hasher),
    tokens: TokenProvider = Depends(get_token_provider),
) -> AuthenticateUser:
    return AuthenticateUser(users, hasher, tokens)


def get_current_user_use_case(
    users: UserRepository = Depends(get_user_repository),
    tokens: TokenProvider = Depends(get_token_provider),
) -> GetCurrentUser:
    return GetCurrentUser(users, tokens)


def get_authenticated_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: GetCurrentUser = Depends(get_current_user_use_case),
) -> User:
    if credentials is None:
        raise AuthenticationRequiredError
    try:
        return current_user.execute(credentials.credentials)
    except InvalidTokenError as exc:
        raise InvalidAccessTokenError from exc


def get_idempotency_key(
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=255),
    ],
) -> str:
    if not idempotency_key.strip():
        raise InvalidIdempotencyKeyError
    return idempotency_key


def get_reservation_settings(request: Request) -> ReservationSettings:
    return request.app.state.reservation_settings


def get_reservation_unit_of_work_factory(
    request: Request,
) -> ReservationUnitOfWorkFactory:
    factory = request.app.state.reservation_unit_of_work_factory
    if factory is not None:
        return factory

    session_factory: sessionmaker[Session] | None = request.app.state.session_factory
    if session_factory is None:
        raise ServiceUnavailableError("Reservation persistence is not configured.")
    factory = SqlAlchemyReservationUnitOfWorkFactory(session_factory)
    request.app.state.reservation_unit_of_work_factory = factory
    return factory


def get_create_reservation(
    settings: ReservationSettings = Depends(get_reservation_settings),
    unit_of_work_factory: ReservationUnitOfWorkFactory = Depends(
        get_reservation_unit_of_work_factory
    ),
) -> CreateReservation:
    return CreateReservation(
        unit_of_work_factory,
        ttl_seconds=settings.ttl_seconds,
        max_seats_per_reservation=settings.max_seats_per_reservation,
    )


def get_confirm_reservation(
    unit_of_work_factory: ReservationUnitOfWorkFactory = Depends(
        get_reservation_unit_of_work_factory
    ),
) -> ConfirmReservation:
    return ConfirmReservation(unit_of_work_factory)


def get_list_purchases(
    unit_of_work_factory: ReservationUnitOfWorkFactory = Depends(
        get_reservation_unit_of_work_factory
    ),
) -> ListPurchases:
    return ListPurchases(unit_of_work_factory)
