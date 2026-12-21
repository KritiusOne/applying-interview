from fastapi import Depends, HTTPException, Request, status

from app.application.ports.auth import PasswordHasher, TokenProvider, UserRepository
from app.application.use_cases.authenticate_user import AuthenticateUser
from app.application.use_cases.get_current_user import GetCurrentUser
from app.application.use_cases.register_user import RegisterUser


def get_user_repository(request: Request) -> UserRepository:
    repository = request.app.state.user_repository
    if repository is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication persistence is not configured.",
        )
    return repository


def get_password_hasher(request: Request) -> PasswordHasher:
    return request.app.state.password_hasher


def get_token_provider(request: Request) -> TokenProvider:
    provider = request.app.state.token_provider
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication signing is not configured.",
        )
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
