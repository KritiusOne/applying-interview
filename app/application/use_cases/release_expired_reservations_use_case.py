from collections.abc import Callable
from datetime import UTC, datetime

from app.application.ports.reservation_ports import ReservationUnitOfWorkFactory


class ReleaseExpiredReservations:
    def __init__(
        self,
        unit_of_work_factory: ReservationUnitOfWorkFactory,
        *,
        batch_size: int,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if (
            isinstance(batch_size, bool)
            or not isinstance(batch_size, int)
            or batch_size <= 0
        ):
            raise ValueError(
                "Reservation expiration batch size must be a positive integer."
            )
        self._unit_of_work_factory = unit_of_work_factory
        self._batch_size = batch_size
        self._clock = clock

    def execute(self, *, now: datetime | None = None) -> int:
        effective_now = self._normalize_now(now) if now is not None else self._now()
        with self._unit_of_work_factory() as uow:
            released = uow.release_expired_reservations(
                now=effective_now,
                limit=self._batch_size,
            )
            uow.commit()
        return released

    def _now(self) -> datetime:
        return self._normalize_now(self._clock())

    @staticmethod
    def _normalize_now(value: datetime) -> datetime:
        return (
            value.replace(tzinfo=UTC)
            if value.tzinfo is None
            else value.astimezone(UTC)
        )
