from collections import defaultdict
from datetime import datetime
from types import TracebackType
from uuid import UUID, uuid4

from sqlalchemy import select, update as sql_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.application.exceptions import IdempotencyClaimConflictError
from app.application.ports.reservation_ports import (
    IdempotencyRecord,
    ReservationRequestOperation,
    ReservationRequestOutcome,
    ReservationUnitOfWork,
)
from app.domain.entities.purchase import Purchase, PurchaseEvent, PurchaseSeat
from app.domain.entities.reservation import Reservation, ReservationState
from app.domain.exceptions.reservation import (
    EventNotFoundError,
    ReservationNotActiveError,
    ReservationNotFoundError,
    SeatNotFoundError,
    SeatOutsideEventStadiumError,
    SeatUnavailableError,
)
from app.infrastructure.persistence.models import (
    EventModel,
    ReservationModel,
    ReservationRequestModel,
    SeatModel,
    TribuneModel,
)


class SqlAlchemyReservationUnitOfWork(ReservationUnitOfWork):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._session: Session | None = None

    def __enter__(self) -> "SqlAlchemyReservationUnitOfWork":
        self._session = self._session_factory()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        if self._session is None:
            return False
        try:
            if exc_type is not None:
                self._session.rollback()
        finally:
            self._session.close()
            self._session = None
        return False

    def commit(self) -> None:
        self._require_session().commit()

    def find_idempotency_record(
        self,
        *,
        user_id: UUID,
        operation: ReservationRequestOperation,
        idempotency_key: str,
    ) -> IdempotencyRecord | None:
        session = self._require_session()
        model = session.scalar(
            select(ReservationRequestModel).where(
                ReservationRequestModel.user_id == user_id,
                ReservationRequestModel.operation == operation,
                ReservationRequestModel.idempotency_key == idempotency_key,
            )
        )
        if model is None:
            return None
        if model.response_status is None or model.response_payload is None:
            raise RuntimeError("Stored idempotency record is incomplete.")
        return IdempotencyRecord(
            request_id=model.id,
            request_hash=model.request_hash,
            response_status=model.response_status,
            response_payload=dict(model.response_payload),
        )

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
    ) -> UUID:
        session = self._require_session()
        request_id = uuid4()
        session.add(
            ReservationRequestModel(
                id=request_id,
                user_id=user_id,
                operation=operation,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                outcome=ReservationRequestOutcome.SUCCEEDED,
                response_status=None,
                response_payload=None,
                event_id=event_id,
                target_request_id=target_request_id,
                created_at=now,
            )
        )
        try:
            session.flush()
        except IntegrityError as exc:
            if _violates_constraint(
                exc, "uq_reservation_requests_user_operation_key"
            ):
                raise IdempotencyClaimConflictError from exc
            raise
        return request_id

    def complete_idempotency(
        self,
        *,
        request_id: UUID,
        response_status: int,
        response_payload: dict[str, object],
    ) -> None:
        session = self._require_session()
        model = session.get(ReservationRequestModel, request_id)
        if model is None:
            raise RuntimeError("Idempotency record was not found.")
        model.response_status = response_status
        model.response_payload = response_payload
        session.flush()

    def ensure_event_and_seats(
        self, *, event_id: UUID, seat_ids: tuple[UUID, ...]
    ) -> None:
        session = self._require_session()
        event = session.get(EventModel, event_id)
        if event is None:
            raise EventNotFoundError
        seats = list(
            session.scalars(
                select(SeatModel).where(SeatModel.id.in_(seat_ids))
            ).all()
        )
        if len(seats) != len(seat_ids):
            raise SeatNotFoundError
        if any(seat.stadium_id != event.stadium_id for seat in seats):
            raise SeatOutsideEventStadiumError

    def lock_active_reservations(
        self, *, event_id: UUID, seat_ids: tuple[UUID, ...]
    ) -> list[Reservation]:
        session = self._require_session()
        models = session.scalars(
            select(ReservationModel)
            .where(
                ReservationModel.event_id == event_id,
                ReservationModel.seat_id.in_(seat_ids),
                ReservationModel.state.in_(
                    (ReservationState.HELD, ReservationState.SOLD)
                ),
            )
            .order_by(ReservationModel.seat_id)
            .with_for_update()
        ).all()
        return [_to_reservation(model) for model in models]

    def release_reservations(
        self, *, reservation_ids: tuple[UUID, ...], now: datetime
    ) -> None:
        if not reservation_ids:
            return
        session = self._require_session()
        session.execute(
            sql_update(ReservationModel)
            .where(
                ReservationModel.id.in_(reservation_ids),
                *_expired_held_conditions(now),
            )
            .values(state=ReservationState.RELEASED, updated_at=now)
            .execution_options(synchronize_session=False)
        )

    def release_expired_reservations(
        self, *, now: datetime, limit: int
    ) -> int:
        session = self._require_session()
        # Materialize the locked, limited batch before updating. With an IN
        # subquery, PostgreSQL 18 planned a semi-join that updated every
        # expired row instead of respecting LIMIT.
        expired_ids = (
            select(ReservationModel.id.label("id"))
            .where(*_expired_held_conditions(now))
            .order_by(ReservationModel.expires_at, ReservationModel.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .cte("expired_reservations")
        )
        result = session.execute(
            sql_update(ReservationModel)
            .where(
                ReservationModel.id.in_(select(expired_ids.c.id)),
                *_expired_held_conditions(now),
            )
            .values(state=ReservationState.RELEASED, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount or 0

    def add_reservations(self, reservations: tuple[Reservation, ...]) -> None:
        session = self._require_session()
        models = [
            ReservationModel(
                id=reservation.id,
                reservation_request_id=reservation.reservation_request_id,
                event_id=reservation.event_id,
                seat_id=reservation.seat_id,
                state=reservation.state,
                expires_at=reservation.expires_at,
                created_at=reservation.created_at,
                updated_at=reservation.updated_at,
            )
            for reservation in sorted(
                reservations, key=lambda item: item.seat_id
            )
        ]
        session.add_all(models)
        try:
            session.flush()
        except IntegrityError as exc:
            if _violates_constraint(exc, "uq_reservations_active_event_seat"):
                raise SeatUnavailableError from exc
            raise

    def ensure_owned_reservation(
        self, *, user_id: UUID, reservation_id: UUID
    ) -> None:
        session = self._require_session()
        request = session.scalar(
            select(ReservationRequestModel).where(
                ReservationRequestModel.id == reservation_id,
                ReservationRequestModel.user_id == user_id,
                ReservationRequestModel.operation
                == ReservationRequestOperation.CREATE_RESERVATION,
            )
        )
        if request is None:
            raise ReservationNotFoundError

    def lock_reservation_rows(self, reservation_id: UUID) -> list[Reservation]:
        session = self._require_session()
        models = session.scalars(
            select(ReservationModel)
            .where(ReservationModel.reservation_request_id == reservation_id)
            .order_by(ReservationModel.seat_id)
            .with_for_update()
        ).all()
        return [_to_reservation(model) for model in models]

    def mark_reservation_sold(
        self, *, reservation_id: UUID, now: datetime
    ) -> int:
        session = self._require_session()
        result = session.execute(
            sql_update(ReservationModel)
            .where(
                ReservationModel.reservation_request_id == reservation_id,
                ReservationModel.state == ReservationState.HELD,
                ReservationModel.expires_at.is_not(None),
                ReservationModel.expires_at > now,
            )
            .values(state=ReservationState.SOLD, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount or 0

    def get_purchase(self, reservation_id: UUID) -> Purchase:
        session = self._require_session()
        rows = session.execute(
            self._purchase_query()
            .where(
                ReservationModel.reservation_request_id == reservation_id,
                ReservationModel.state == ReservationState.SOLD,
            )
            .order_by(
                TribuneModel.name,
                SeatModel.row_label,
                SeatModel.seat_number,
                SeatModel.id,
            )
        ).all()
        if not rows:
            raise ReservationNotActiveError
        return _build_purchase(reservation_id, rows)

    def list_purchases(self, user_id: UUID) -> list[Purchase]:
        session = self._require_session()
        rows = session.execute(
            self._purchase_query()
            .join(
                ReservationRequestModel,
                (ReservationModel.reservation_request_id == ReservationRequestModel.id)
                & (ReservationModel.event_id == ReservationRequestModel.event_id),
            )
            .where(
                ReservationRequestModel.user_id == user_id,
                ReservationRequestModel.operation
                == ReservationRequestOperation.CREATE_RESERVATION,
            )
            .order_by(
                ReservationModel.reservation_request_id,
                TribuneModel.name,
                SeatModel.row_label,
                SeatModel.seat_number,
                SeatModel.id,
            )
        ).all()

        grouped: dict[UUID, list[object]] = defaultdict(list)
        for row in rows:
            reservation = row[0]
            grouped[reservation.reservation_request_id].append(row)

        purchases = [
            _build_purchase(reservation_id, grouped_rows)
            for reservation_id, grouped_rows in grouped.items()
        ]
        return sorted(
            purchases,
            key=lambda purchase: (purchase.created_at, str(purchase.id)),
            reverse=True,
        )

    @staticmethod
    def _purchase_query():
        return (
            select(ReservationModel, EventModel, SeatModel, TribuneModel)
            .join(EventModel, ReservationModel.event_id == EventModel.id)
            .join(SeatModel, ReservationModel.seat_id == SeatModel.id)
            .join(TribuneModel, SeatModel.tribune_id == TribuneModel.id)
        )

    def _require_session(self) -> Session:
        if self._session is None:
            raise RuntimeError("Unit of work must be used inside a context manager.")
        return self._session


class SqlAlchemyReservationUnitOfWorkFactory:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def __call__(self) -> SqlAlchemyReservationUnitOfWork:
        return SqlAlchemyReservationUnitOfWork(self._session_factory)


def _expired_held_conditions(now: datetime) -> tuple[object, ...]:
    return (
        ReservationModel.state == ReservationState.HELD,
        ReservationModel.expires_at.is_not(None),
        ReservationModel.expires_at <= now,
    )


def _to_reservation(model: ReservationModel) -> Reservation:
    return Reservation(
        id=model.id,
        reservation_request_id=model.reservation_request_id,
        event_id=model.event_id,
        seat_id=model.seat_id,
        state=ReservationState(model.state),
        expires_at=model.expires_at,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _build_purchase(
    reservation_id: UUID, rows: list[object]
) -> Purchase:
    first_reservation, first_event, _, _ = rows[0]
    seats = []
    states: set[ReservationState] = set()
    created_at = first_reservation.created_at
    updated_at = first_reservation.updated_at
    expires_at = first_reservation.expires_at
    for reservation, event, seat, tribune in rows:
        states.add(ReservationState(reservation.state))
        seats.append(
            PurchaseSeat(
                id=seat.id,
                tribune=tribune.name,
                row=seat.row_label,
                number=seat.seat_number,
            )
        )
        if reservation.created_at < created_at:
            created_at = reservation.created_at
        if reservation.updated_at > updated_at:
            updated_at = reservation.updated_at
        if expires_at is None and reservation.expires_at is not None:
            expires_at = reservation.expires_at
    if len(states) != 1:
        raise RuntimeError("Reservation rows have inconsistent states.")
    status = next(iter(states))
    return Purchase(
        id=reservation_id,
        event=PurchaseEvent(
            id=first_event.id,
            name=first_event.name,
            starts_at=first_event.starts_at,
        ),
        seats=tuple(seats),
        status=status,
        created_at=created_at,
        confirmed_at=(
            updated_at if status is ReservationState.SOLD else None
        ),
        expires_at=(
            expires_at
            if status in (ReservationState.HELD, ReservationState.RELEASED)
            else None
        ),
    )


def _violates_constraint(exc: IntegrityError, constraint_name: str) -> bool:
    diagnostic = getattr(exc.orig, "diag", None)
    actual_name = getattr(diagnostic, "constraint_name", None)
    if actual_name == constraint_name:
        return True
    return constraint_name in str(exc.orig)
