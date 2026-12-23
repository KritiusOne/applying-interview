from datetime import datetime
from enum import Enum
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SqlEnum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.application.ports.reservation_ports import (
    ReservationRequestOperation,
    ReservationRequestOutcome,
)
from app.domain.entities.reservation import ReservationState


class Base(DeclarativeBase):
    pass


def _enum_values(enum_class: type[Enum]) -> list[str]:
    return [member.value for member in enum_class]


class UserModel(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index(
            "uq_users_email_ci",
            text("lower(email)"),
            unique=True,
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class StadiumModel(Base):
    __tablename__ = "stadiums"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)


class TribuneModel(Base):
    __tablename__ = "tribunes"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    stadium_id: Mapped[UUID] = mapped_column(
        ForeignKey("stadiums.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)


class SeatModel(Base):
    __tablename__ = "seats"
    __table_args__ = (
        UniqueConstraint(
            "tribune_id", "row_label", "seat_number", name="uq_seats_location"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tribune_id: Mapped[UUID] = mapped_column(
        ForeignKey("tribunes.id"), nullable=False
    )
    stadium_id: Mapped[UUID] = mapped_column(
        ForeignKey("stadiums.id"), nullable=False
    )
    row_label: Mapped[str] = mapped_column(String(16), nullable=False)
    seat_number: Mapped[int] = mapped_column(Integer, nullable=False)


class EventModel(Base):
    __tablename__ = "events"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    stadium_id: Mapped[UUID] = mapped_column(
        ForeignKey("stadiums.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReservationRequestModel(Base):
    __tablename__ = "reservation_requests"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "operation",
            "idempotency_key",
            name="uq_reservation_requests_user_operation_key",
        ),
        UniqueConstraint(
            "id", "event_id", name="uq_reservation_requests_id_event"
        ),
        CheckConstraint(
            "(operation = 'create_reservation' AND event_id IS NOT NULL "
            "AND target_request_id IS NULL) OR "
            "(operation = 'confirm_reservation' AND event_id IS NULL "
            "AND target_request_id IS NOT NULL)",
            name="ck_reservation_requests_operation_target",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), nullable=False)
    operation: Mapped[ReservationRequestOperation] = mapped_column(
        SqlEnum(
            ReservationRequestOperation,
            name="request_operation",
            values_callable=_enum_values,
        ),
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[ReservationRequestOutcome] = mapped_column(
        SqlEnum(
            ReservationRequestOutcome,
            name="reservation_request_outcome",
            values_callable=_enum_values,
        ),
        nullable=False,
    )
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_payload: Mapped[object | None] = mapped_column(JSONB, nullable=True)
    event_id: Mapped[UUID | None] = mapped_column(ForeignKey("events.id"))
    target_request_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("reservation_requests.id")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ReservationModel(Base):
    __tablename__ = "reservations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["reservation_request_id", "event_id"],
            ["reservation_requests.id", "reservation_requests.event_id"],
            name="fk_reservations_request_event",
        ),
        Index(
            "uq_reservations_active_event_seat",
            "event_id",
            "seat_id",
            unique=True,
            postgresql_where=text("state IN ('held', 'sold')"),
        ),
        Index(
            "ix_reservations_expiration_held",
            "expires_at",
            "id",
            postgresql_where=text("state = 'held' AND expires_at IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    reservation_request_id: Mapped[UUID] = mapped_column(nullable=False)
    event_id: Mapped[UUID] = mapped_column(
        ForeignKey("events.id"), nullable=False
    )
    seat_id: Mapped[UUID] = mapped_column(ForeignKey("seats.id"), nullable=False)
    state: Mapped[ReservationState] = mapped_column(
        SqlEnum(
            ReservationState,
            name="reservation_state",
            values_callable=_enum_values,
        ),
        nullable=False,
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
