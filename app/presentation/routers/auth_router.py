from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.application.use_cases.authenticate_user_use_case import AuthenticateUser
from app.application.use_cases.get_current_user_use_case import GetCurrentUser
from app.application.use_cases.register_user_use_case import RegisterUser
from app.domain.exceptions.authentication import (
    DuplicateEmailError,
    InvalidCredentialsError,
    InvalidTokenError,
)
from app.presentation.dependencies import (
    get_authenticate_user,
    get_current_user_use_case,
    get_register_user,
)
from app.presentation.schemas.auth import (
    CredentialsRequest,
    TokenResponse,
    UserResponse,
)

router = APIRouter()
bearer_scheme = HTTPBearer(auto_error=False)


@router.post(
    "/users",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["authentication"],
)
def signup(
    credentials: CredentialsRequest,
    register_user: RegisterUser = Depends(get_register_user),
) -> TokenResponse:
    try:
        _, token, expires_in = register_user.execute(
            str(credentials.email), credentials.password.get_secret_value()
        )
    except DuplicateEmailError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.post(
    "/sessions",
    response_model=TokenResponse,
    tags=["authentication"],
)
def login(
    credentials: CredentialsRequest,
    authenticate_user: AuthenticateUser = Depends(get_authenticate_user),
) -> TokenResponse:
    try:
        _, token, expires_in = authenticate_user.execute(
            str(credentials.email), credentials.password.get_secret_value()
        )
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return TokenResponse(access_token=token, expires_in=expires_in)


@router.get(
    "/users/me",
    response_model=UserResponse,
    tags=["authentication"],
)
def get_me(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: GetCurrentUser = Depends(get_current_user_use_case),
) -> UserResponse:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        user = current_user.execute(credentials.credentials)
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    return UserResponse(id=user.id, email=user.email, created_at=user.created_at)
