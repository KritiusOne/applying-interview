from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.domain.entities.reservation import ReservationState


@dataclass(frozen=True, slots=True)
class PurchaseEvent:
    id: UUID
    name: str
    starts_at: datetime | None


@dataclass(frozen=True, slots=True)
class PurchaseSeat:
    id: UUID
    tribune: str
    row: str
    number: int


@dataclass(frozen=True, slots=True)
class Purchase:
    id: UUID
    event: PurchaseEvent
    seats: tuple[PurchaseSeat, ...]
    status: ReservationState
    created_at: datetime
    confirmed_at: datetime | None = None
    expires_at: datetime | None = None
