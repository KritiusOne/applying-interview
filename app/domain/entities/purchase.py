from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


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
    confirmed_at: datetime
    status: str = "confirmed"
