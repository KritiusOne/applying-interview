from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from uuid import UUID


class ReservationState(str, Enum):
    HELD = "held"
    SOLD = "sold"
    RELEASED = "released"


@dataclass(frozen=True, slots=True)
class Reservation:
    id: UUID
    reservation_request_id: UUID
    event_id: UUID
    seat_id: UUID
    state: ReservationState
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime

    def is_expired(self, now: datetime) -> bool:
        return (
            self.state is ReservationState.HELD
            and self.expires_at is not None
            and self.expires_at <= now
        )

    def can_be_confirmed(self, now: datetime) -> bool:
        return (
            self.state is ReservationState.HELD
            and self.expires_at is not None
            and self.expires_at > now
        )
