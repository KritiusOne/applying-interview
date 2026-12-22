from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.application.ports.auth_ports import UserRepository
from app.domain.entities.user import User
from app.domain.exceptions.authentication import DuplicateEmailError
from app.infrastructure.persistence.models import UserModel


class SqlAlchemyUserRepository(UserRepository):
    _email_index_name = "uq_users_email_ci"

    def __init__(self, session: Session) -> None:
        self._session = session

    def find_by_email(self, email: str) -> User | None:
        model = self._session.scalar(
            select(UserModel).where(func.lower(UserModel.email) == email)
        )
        return self._to_entity(model) if model is not None else None

    def find_by_id(self, user_id: UUID) -> User | None:
        model = self._session.get(UserModel, user_id)
        return self._to_entity(model) if model is not None else None

    def add(self, user: User) -> None:
        self._session.add(
            UserModel(
                id=user.id,
                email=user.email,
                password_hash=user.password_hash,
                created_at=user.created_at,
            )
        )
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            if self._is_email_collision(exc):
                raise DuplicateEmailError from exc
            raise

    @classmethod
    def _is_email_collision(cls, exc: IntegrityError) -> bool:
        diagnostic = getattr(exc.orig, "diag", None)
        constraint_name = getattr(diagnostic, "constraint_name", None)
        if constraint_name == cls._email_index_name:
            return True
        return cls._email_index_name in str(exc.orig)

    @staticmethod
    def _to_entity(model: UserModel) -> User:
        return User(
            id=model.id,
            email=model.email,
            password_hash=model.password_hash,
            created_at=model.created_at,
        )
