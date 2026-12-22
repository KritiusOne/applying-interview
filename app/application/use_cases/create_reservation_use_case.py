from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from app.application.exceptions import (
    IdempotencyClaimConflictError,
    IdempotencyConflictError,
)
from app.application.ports.reservation_ports import (
    IdempotencyRecord,
    ReservationRequestOperation,
    ReservationUnitOfWorkFactory,
)
from app.application.reservation_support import (
    OperationResult,
    create_reservation_fingerprint,
    reservation_response_data,
)
from app.domain.entities.reservation import Reservation, ReservationState
from app.domain.exceptions.reservation import (
    InvalidReservationRequestError,
    SeatUnavailableError,
)


class CreateReservation:
    def __init__(
        self,
        unit_of_work_factory: ReservationUnitOfWorkFactory,
        *,
        ttl_seconds: int,
        max_seats_per_reservation: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._ttl_seconds = ttl_seconds
        self._max_seats_per_reservation = max_seats_per_reservation
        self._clock = clock

    def execute(
        self,
        *,
        user_id: UUID,
        idempotency_key: str,
        event_id: UUID,
        seat_ids: tuple[UUID, ...],
    ) -> OperationResult:
        if not seat_ids:
            raise InvalidReservationRequestError(
                "At least one seat identifier is required."
            )
        if len(set(seat_ids)) != len(seat_ids):
            raise InvalidReservationRequestError(
                "Seat identifiers must be unique."
            )
        if len(seat_ids) > self._max_seats_per_reservation:
            raise InvalidReservationRequestError(
                "The reservation exceeds the maximum number of seats allowed."
            )

        normalized_seat_ids = tuple(sorted(seat_ids))
        request_hash = create_reservation_fingerprint(event_id, normalized_seat_ids)
        now = self._now()
        expires_at = now + timedelta(seconds=self._ttl_seconds)

        try:
            with self._unit_of_work_factory() as uow:
                existing = uow.find_idempotency_record(
                    user_id=user_id,
                    operation=ReservationRequestOperation.CREATE_RESERVATION,
                    idempotency_key=idempotency_key,
                )
                if existing is not None:
                    return self._replay(existing, request_hash)

                uow.ensure_event_and_seats(
                    event_id=event_id, seat_ids=normalized_seat_ids
                )
                request_id = uow.claim_idempotency(
                    user_id=user_id,
                    operation=ReservationRequestOperation.CREATE_RESERVATION,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    event_id=event_id,
                    target_request_id=None,
                    now=now,
                )
                active = uow.lock_active_reservations(
                    event_id=event_id, seat_ids=normalized_seat_ids
                )
                expired_ids = tuple(
                    reservation.id for reservation in active if reservation.is_expired(now)
                )
                if expired_ids:
                    uow.release_reservations(reservation_ids=expired_ids, now=now)
                expired_set = set(expired_ids)
                if any(reservation.id not in expired_set for reservation in active):
                    raise SeatUnavailableError

                reservations = tuple(
                    Reservation(
                        id=uuid4(),
                        reservation_request_id=request_id,
                        event_id=event_id,
                        seat_id=seat_id,
                        state=ReservationState.HELD,
                        expires_at=expires_at,
                        created_at=now,
                        updated_at=now,
                    )
                    for seat_id in normalized_seat_ids
                )
                uow.add_reservations(reservations)

                payload = reservation_response_data(
                    reservation_id=request_id,
                    event_id=event_id,
                    seat_ids=normalized_seat_ids,
                    expires_at=expires_at,
                )
                uow.complete_idempotency(
                    request_id=request_id,
                    response_status=201,
                    response_payload=payload,
                )
                uow.commit()
                return OperationResult(status_code=201, data=payload)
        except IdempotencyClaimConflictError:
            with self._unit_of_work_factory() as uow:
                existing = uow.find_idempotency_record(
                    user_id=user_id,
                    operation=ReservationRequestOperation.CREATE_RESERVATION,
                    idempotency_key=idempotency_key,
                )
                if existing is None:
                    raise IdempotencyConflictError from None
                return self._replay(existing, request_hash)

    def _now(self) -> datetime:
        now = self._clock()
        return now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)

    @staticmethod
    def _replay(record: IdempotencyRecord, request_hash: str) -> OperationResult:
        if record.request_hash != request_hash:
            raise IdempotencyConflictError
        return OperationResult(
            status_code=record.response_status,
            data=record.response_payload,
        )
