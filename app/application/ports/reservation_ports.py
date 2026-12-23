from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from types import TracebackType
from typing import Protocol, Self
from uuid import UUID

from app.domain.entities.purchase import Purchase
from app.domain.entities.reservation import Reservation


class ReservationRequestOperation(str, Enum):
    CREATE_RESERVATION = "create_reservation"
    CONFIRM_RESERVATION = "confirm_reservation"


class ReservationRequestOutcome(str, Enum):
    SUCCEEDED = "succeeded"


@dataclass(frozen=True, slots=True)
class IdempotencyRecord:
    request_id: UUID
    request_hash: str
    response_status: int
    response_payload: dict[str, object]


class ReservationUnitOfWork(Protocol):
    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool: ...

    def commit(self) -> None: ...

    def find_idempotency_record(
        self,
        *,
        user_id: UUID,
        operation: ReservationRequestOperation,
        idempotency_key: str,
    ) -> IdempotencyRecord | None: ...

    def claim_idempotency(
        self,
        *,
        user_id: UUID,
        operation: ReservationRequestOperation,
        idempotency_key: str,
        request_hash: str,
        event_id: UUID | None,
        target_request_id: UUID | None,
        now: datetime,
    ) -> UUID: ...

    def complete_idempotency(
        self,
        *,
        request_id: UUID,
        response_status: int,
        response_payload: dict[str, object],
    ) -> None: ...

    def ensure_event_and_seats(
        self, *, event_id: UUID, seat_ids: tuple[UUID, ...]
    ) -> None: ...

    def lock_active_reservations(
        self, *, event_id: UUID, seat_ids: tuple[UUID, ...]
    ) -> list[Reservation]: ...

    def release_reservations(
        self, *, reservation_ids: tuple[UUID, ...], now: datetime
    ) -> None: ...

    def release_expired_reservations(
        self, *, now: datetime, limit: int
    ) -> int: ...

    def add_reservations(self, reservations: tuple[Reservation, ...]) -> None: ...

    def ensure_owned_reservation(
        self, *, user_id: UUID, reservation_id: UUID
    ) -> None: ...

    def lock_reservation_rows(self, reservation_id: UUID) -> list[Reservation]: ...

    def mark_reservation_sold(
        self, *, reservation_id: UUID, now: datetime
    ) -> int: ...

    def get_purchase(self, reservation_id: UUID) -> Purchase: ...

    def list_purchases(self, user_id: UUID) -> list[Purchase]: ...


class ReservationUnitOfWorkFactory(Protocol):
    def __call__(self) -> ReservationUnitOfWork: ...
