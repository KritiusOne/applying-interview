from __future__ import annotations

import argparse
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from threading import Event

from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.application.ports.reservation_ports import ReservationUnitOfWorkFactory
from app.application.use_cases.release_expired_reservations_use_case import (
    ReleaseExpiredReservations,
)
from app.infrastructure.config.config import Settings
from app.infrastructure.config.database import DatabasePoolSettings
from app.infrastructure.config.reservation import ReservationExpirationSettings
from app.infrastructure.persistence.database import (
    create_database_engine,
    create_session_factory,
)
from app.infrastructure.persistence.reservation_unit_of_work import (
    SqlAlchemyReservationUnitOfWorkFactory,
)

BASE_SCHEDULE_CADENCE_SECONDS = 60
LOGGER = logging.getLogger(__name__)


class ExpirationRunOutcome(str, Enum):
    DISABLED = "disabled"
    SKIPPED_INTERVAL = "skipped_interval"
    NO_EXPIRED = "no_expired"
    BACKLOG_EXHAUSTED = "backlog_exhausted"
    MAX_BATCHES_REACHED = "max_batches_reached"
    MAX_RUN_SECONDS_REACHED = "max_run_seconds_reached"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ExpirationRunResult:
    outcome: ExpirationRunOutcome
    released: int
    batches: int
    effective_at: datetime
    duration_seconds: float
    error_code: str | None = None

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "outcome": self.outcome.value,
            "released": self.released,
            "batches": self.batches,
            "effective_at": self.effective_at.isoformat().replace("+00:00", "Z"),
            "duration_seconds": round(self.duration_seconds, 6),
        }
        if self.error_code is not None:
            payload["error_code"] = self.error_code
        return payload


class ReleaseExpiredReservationsJob:
    def __init__(
        self,
        use_case: ReleaseExpiredReservations,
        *,
        settings: ReservationExpirationSettings,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
        logger: logging.Logger | None = None,
    ) -> None:
        self._use_case = use_case
        self._settings = settings
        self._clock = clock
        self._monotonic = monotonic
        self._logger = logger or LOGGER

    def run_once(self) -> ExpirationRunResult:
        effective_at = _normalize_utc(self._clock())
        if not self._settings.enabled:
            self._logger.info("reservation_expiration_run_disabled")
            return ExpirationRunResult(
                outcome=ExpirationRunOutcome.DISABLED,
                released=0,
                batches=0,
                effective_at=effective_at,
                duration_seconds=0.0,
            )

        started_at = self._monotonic()
        self._logger.info(
            "reservation_expiration_run_started effective_at=%s",
            effective_at.isoformat(),
        )
        released_total = 0
        batches = 0
        outcome = ExpirationRunOutcome.MAX_BATCHES_REACHED

        for _ in range(self._settings.max_batches):
            if (
                self._settings.max_run_seconds is not None
                and self._monotonic() - started_at
                >= self._settings.max_run_seconds
            ):
                outcome = ExpirationRunOutcome.MAX_RUN_SECONDS_REACHED
                break

            try:
                released = self._use_case.execute(now=effective_at)
            except Exception as exc:
                error_code = _normalized_error_code(exc)
                duration_seconds = max(0.0, self._monotonic() - started_at)
                self._logger.error(
                    "reservation_expiration_run_failed effective_at=%s "
                    "batches=%d released=%d duration_seconds=%.3f error_code=%s",
                    effective_at.isoformat(),
                    batches,
                    released_total,
                    duration_seconds,
                    error_code,
                )
                return ExpirationRunResult(
                    outcome=ExpirationRunOutcome.FAILED,
                    released=released_total,
                    batches=batches,
                    effective_at=effective_at,
                    duration_seconds=duration_seconds,
                    error_code=error_code,
                )

            batches += 1
            released_total += released
            if released == 0:
                outcome = (
                    ExpirationRunOutcome.NO_EXPIRED
                    if released_total == 0
                    else ExpirationRunOutcome.BACKLOG_EXHAUSTED
                )
                break

        duration_seconds = max(0.0, self._monotonic() - started_at)
        self._logger.info(
            "reservation_expiration_run_finished effective_at=%s outcome=%s "
            "batches=%d released=%d duration_seconds=%.3f",
            effective_at.isoformat(),
            outcome.value,
            batches,
            released_total,
            duration_seconds,
        )
        return ExpirationRunResult(
            outcome=outcome,
            released=released_total,
            batches=batches,
            effective_at=effective_at,
            duration_seconds=duration_seconds,
        )

    def run_forever(
        self,
        *,
        sleeper: Callable[[float], None] = time.sleep,
        stop_event: Event | None = None,
    ) -> None:
        if not self._settings.enabled:
            self._logger.info("reservation_expiration_worker_disabled")
            return
        while True:
            self.run_once()
            if stop_event is not None and stop_event.is_set():
                return
            sleeper(self._settings.interval_seconds)
            print("intervalo completado", flush=True)
            if stop_event is not None and stop_event.is_set():
                return


def expiration_settings_from_settings(
    settings: Settings,
) -> ReservationExpirationSettings:
    return ReservationExpirationSettings(
        enabled=settings.reservation_expiration_enabled,
        interval_seconds=settings.reservation_expiration_interval_seconds,
        batch_size=settings.reservation_expiration_batch_size,
        max_batches=settings.reservation_expiration_max_batches,
        max_run_seconds=settings.reservation_expiration_max_run_seconds,
    )


def load_job_configuration() -> tuple[Settings, ReservationExpirationSettings]:
    current = Settings()
    return current, expiration_settings_from_settings(current)


def run_expiration_once(
    *,
    expiration_settings: ReservationExpirationSettings,
    database_url: str | URL | None = None,
    database_pool_settings: DatabasePoolSettings | None = None,
    unit_of_work_factory: ReservationUnitOfWorkFactory | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    monotonic: Callable[[], float] = time.monotonic,
    logger: logging.Logger | None = None,
) -> ExpirationRunResult:
    active_logger = logger or LOGGER
    if not expiration_settings.enabled:
        active_logger.info("reservation_expiration_run_disabled")
        return ExpirationRunResult(
            outcome=ExpirationRunOutcome.DISABLED,
            released=0,
            batches=0,
            effective_at=_normalize_utc(clock()),
            duration_seconds=0.0,
        )

    engine: Engine | None = None
    if unit_of_work_factory is None:
        if database_url is None:
            raise RuntimeError("DATABASE_URL must be configured.")
        engine = create_database_engine(
            database_url,
            pool_settings=database_pool_settings,
        )
        session_factory = create_session_factory(engine)
        unit_of_work_factory = SqlAlchemyReservationUnitOfWorkFactory(
            session_factory
        )

    try:
        use_case = ReleaseExpiredReservations(
            unit_of_work_factory,
            batch_size=expiration_settings.batch_size,
            clock=clock,
        )
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=expiration_settings,
            clock=clock,
            monotonic=monotonic,
            logger=active_logger,
        )
        return job.run_once()
    finally:
        if engine is not None:
            engine.dispose()


def is_scheduled_invocation_due(
    *,
    scheduled_at: datetime,
    interval_seconds: int,
    base_cadence_seconds: int = BASE_SCHEDULE_CADENCE_SECONDS,
) -> bool:
    normalized = _normalize_utc(scheduled_at)
    timestamp = int(normalized.timestamp())
    return (
        timestamp // interval_seconds
        > (timestamp - base_cadence_seconds) // interval_seconds
    )


def handle_scheduled_event(
    event: dict[str, object] | None,
    *,
    expiration_settings: ReservationExpirationSettings,
    database_url: str | URL | None = None,
    database_pool_settings: DatabasePoolSettings | None = None,
    unit_of_work_factory: ReservationUnitOfWorkFactory | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    monotonic: Callable[[], float] = time.monotonic,
    logger: logging.Logger | None = None,
) -> ExpirationRunResult:
    active_logger = logger or LOGGER
    if not expiration_settings.enabled:
        return run_expiration_once(
            expiration_settings=expiration_settings,
            clock=clock,
            monotonic=monotonic,
            logger=active_logger,
        )
    if unit_of_work_factory is None and database_url is None:
        raise RuntimeError("DATABASE_URL must be configured.")

    scheduled_at = _scheduled_event_time(event, clock)
    if not is_scheduled_invocation_due(
        scheduled_at=scheduled_at,
        interval_seconds=expiration_settings.interval_seconds,
    ):
        effective_at = _normalize_utc(clock())
        active_logger.info(
            "reservation_expiration_invocation_skipped scheduled_at=%s "
            "effective_at=%s interval_seconds=%d",
            scheduled_at.isoformat(),
            effective_at.isoformat(),
            expiration_settings.interval_seconds,
        )
        return ExpirationRunResult(
            outcome=ExpirationRunOutcome.SKIPPED_INTERVAL,
            released=0,
            batches=0,
            effective_at=effective_at,
            duration_seconds=0.0,
        )

    try:
        return run_expiration_once(
            expiration_settings=expiration_settings,
            database_url=database_url,
            database_pool_settings=database_pool_settings,
            unit_of_work_factory=unit_of_work_factory,
            clock=clock,
            monotonic=monotonic,
            logger=active_logger,
        )
    except Exception as exc:
        error_code = _normalized_error_code(exc)
        effective_at = _normalize_utc(clock())
        active_logger.error(
            "reservation_expiration_run_failed effective_at=%s "
            "batches=0 released=0 duration_seconds=0.000 error_code=%s",
            effective_at.isoformat(),
            error_code,
        )
        return ExpirationRunResult(
            outcome=ExpirationRunOutcome.FAILED,
            released=0,
            batches=0,
            effective_at=effective_at,
            duration_seconds=0.0,
            error_code=error_code,
        )


def handler(
    event: dict[str, object] | None,
    context: object | None = None,
) -> dict[str, object]:
    del context
    current_settings, expiration_settings = load_job_configuration()
    if not expiration_settings.enabled:
        result = run_expiration_once(
            expiration_settings=expiration_settings,
            logger=LOGGER,
        )
        return result.to_dict()

    database_url = (
        current_settings.database_url.get_secret_value()
        if current_settings.database_url is not None
        else None
    )
    result = handle_scheduled_event(
        event,
        expiration_settings=expiration_settings,
        database_url=database_url,
        database_pool_settings=current_settings.database_pool_settings(),
        logger=LOGGER,
    )
    return result.to_dict()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Release expired held reservations in bounded batches."
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one bounded execution and exit instead of looping.",
    )
    args = parser.parse_args(argv)

    print(
        f"release_expired_reservations job started at {__file__}",
        flush=True,
    )

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    current_settings, expiration_settings = load_job_configuration()
    if not expiration_settings.enabled:
        LOGGER.info("reservation_expiration_worker_disabled")
        return 0
    if current_settings.database_url is None:
        raise RuntimeError("DATABASE_URL must be configured.")
    database_url = current_settings.database_url.get_secret_value()
    database_pool_settings = current_settings.database_pool_settings()

    if args.once:
        result = run_expiration_once(
            expiration_settings=expiration_settings,
            database_url=database_url,
            database_pool_settings=database_pool_settings,
            logger=LOGGER,
        )
        return 1 if result.outcome is ExpirationRunOutcome.FAILED else 0

    engine = create_database_engine(
        database_url,
        pool_settings=database_pool_settings,
    )
    try:
        session_factory: sessionmaker[Session] = create_session_factory(engine)
        unit_of_work_factory = SqlAlchemyReservationUnitOfWorkFactory(
            session_factory
        )
        use_case = ReleaseExpiredReservations(
            unit_of_work_factory,
            batch_size=expiration_settings.batch_size,
        )
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=expiration_settings,
            logger=LOGGER,
        )
        try:
            job.run_forever()
        except KeyboardInterrupt:
            LOGGER.info("reservation_expiration_worker_stopped")
    finally:
        engine.dispose()
    return 0


def _scheduled_event_time(
    event: dict[str, object] | None,
    clock: Callable[[], datetime],
) -> datetime:
    if isinstance(event, dict):
        raw_time = event.get("time")
        if isinstance(raw_time, str):
            try:
                return _normalize_utc(
                    datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                )
            except ValueError:
                pass
    return _normalize_utc(clock())


def _normalize_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _normalized_error_code(exc: BaseException) -> str:
    if isinstance(exc, SQLAlchemyError):
        return "persistence_error"
    if isinstance(exc, TimeoutError):
        return "timeout"
    return "unexpected_error"


if __name__ == "__main__":
    raise SystemExit(main())
