import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from app.domain.entities.purchase import Purchase
from app.domain.entities.reservation import ReservationState


@dataclass(frozen=True, slots=True)
class OperationResult:
    status_code: int
    data: dict[str, object]


def create_reservation_fingerprint(
    event_id: UUID, seat_ids: tuple[UUID, ...]
) -> str:
    payload = {
        "event_id": str(event_id),
        "seat_ids": [str(seat_id) for seat_id in seat_ids],
    }
    return _hash_payload(payload)


def confirm_reservation_fingerprint(reservation_id: UUID) -> str:
    return _hash_payload({"reservation_id": str(reservation_id)})


def _hash_payload(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def isoformat_utc(value: datetime) -> str:
    if value.tzinfo is None:
        normalized = value.replace(tzinfo=UTC)
    else:
        normalized = value.astimezone(UTC)
    return normalized.isoformat().replace("+00:00", "Z")


def reservation_response_data(
    *,
    reservation_id: UUID,
    event_id: UUID,
    seat_ids: tuple[UUID, ...],
    expires_at: datetime,
) -> dict[str, object]:
    return {
        "id": str(reservation_id),
        "event_id": str(event_id),
        "seat_ids": [str(seat_id) for seat_id in seat_ids],
        "status": "held",
        "expires_at": isoformat_utc(expires_at),
    }


def purchase_response_data(purchase: Purchase) -> dict[str, object]:
    data: dict[str, object] = {
        "id": str(purchase.id),
        "event": {
            "id": str(purchase.event.id),
            "name": purchase.event.name,
            "starts_at": (
                isoformat_utc(purchase.event.starts_at)
                if purchase.event.starts_at is not None
                else None
            ),
        },
        "seats": [
            {
                "id": str(seat.id),
                "tribune": seat.tribune,
                "row": seat.row,
                "number": seat.number,
            }
            for seat in purchase.seats
        ],
        "status": purchase.status.value,
    }
    if purchase.status is ReservationState.SOLD:
        if purchase.confirmed_at is not None:
            data["confirmed_at"] = isoformat_utc(purchase.confirmed_at)
    elif purchase.expires_at is not None:
        data["expires_at"] = isoformat_utc(purchase.expires_at)
    return data
