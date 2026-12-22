from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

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
    confirm_reservation_fingerprint,
    purchase_response_data,
)
from app.domain.entities.reservation import ReservationState
from app.domain.exceptions.reservation import (
    ReservationExpiredError,
    ReservationNotActiveError,
    ReservationNotFoundError,
)


class ConfirmReservation:
    def __init__(
        self,
        unit_of_work_factory: ReservationUnitOfWorkFactory,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock

    def execute(
        self,
        *,
        user_id: UUID,
        idempotency_key: str,
        reservation_id: UUID,
    ) -> OperationResult:
        request_hash = confirm_reservation_fingerprint(reservation_id)

        try:
            with self._unit_of_work_factory() as uow:
                existing = uow.find_idempotency_record(
                    user_id=user_id,
                    operation=ReservationRequestOperation.CONFIRM_RESERVATION,
                    idempotency_key=idempotency_key,
                )
                if existing is not None:
                    return self._replay(existing, request_hash)

                uow.ensure_owned_reservation(
                    user_id=user_id, reservation_id=reservation_id
                )
                now = self._now()
                request_id = uow.claim_idempotency(
                    user_id=user_id,
                    operation=ReservationRequestOperation.CONFIRM_RESERVATION,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    event_id=None,
                    target_request_id=reservation_id,
                    now=now,
                )
                reservations = uow.lock_reservation_rows(reservation_id)
                if not reservations:
                    raise ReservationNotFoundError

                if all(
                    reservation.state is ReservationState.SOLD
                    for reservation in reservations
                ):
                    payload = purchase_response_data(
                        uow.get_purchase(reservation_id)
                    )
                    uow.complete_idempotency(
                        request_id=request_id,
                        response_status=200,
                        response_payload=payload,
                    )
                    uow.commit()
                    return OperationResult(status_code=200, data=payload)

                if any(
                    reservation.state is not ReservationState.HELD
                    for reservation in reservations
                ):
                    raise ReservationNotActiveError

                if any(
                    not reservation.can_be_confirmed(now)
                    for reservation in reservations
                ):
                    raise ReservationExpiredError

                updated = uow.mark_reservation_sold(
                    reservation_id=reservation_id, now=now
                )
                if updated != len(reservations):
                    raise ReservationNotActiveError

                payload = purchase_response_data(uow.get_purchase(reservation_id))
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
                    operation=ReservationRequestOperation.CONFIRM_RESERVATION,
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
