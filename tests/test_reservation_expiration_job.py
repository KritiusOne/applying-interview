import logging
import os
import unittest
from datetime import UTC, datetime, timedelta, timezone
from threading import Event
from types import TracebackType
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.application.use_cases.release_expired_reservations_use_case import (
    ReleaseExpiredReservations,
)
from app.infrastructure.config.config import Settings
from app.infrastructure.config.reservation import ReservationExpirationSettings
from app.infrastructure.jobs import release_expired_reservations as job_module
from app.infrastructure.jobs.release_expired_reservations import (
    ExpirationRunOutcome,
    ExpirationRunResult,
    ReleaseExpiredReservationsJob,
    expiration_settings_from_settings,
    handle_scheduled_event,
    handler,
    is_scheduled_invocation_due,
    run_expiration_once,
)


class FakeUnitOfWork:
    def __init__(
        self,
        *,
        released: int = 0,
        fail_release: bool = False,
        fail_commit: bool = False,
    ) -> None:
        self.released = released
        self.fail_release = fail_release
        self.fail_commit = fail_commit
        self.calls: list[tuple[datetime, int]] = []
        self.committed = False
        self.rolled_back = False

    def __enter__(self) -> "FakeUnitOfWork":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool:
        self.rolled_back = exc_type is not None
        return False

    def release_expired_reservations(
        self, *, now: datetime, limit: int
    ) -> int:
        self.calls.append((now, limit))
        if self.fail_release:
            raise RuntimeError("release failed")
        return self.released

    def commit(self) -> None:
        if self.fail_commit:
            raise RuntimeError("commit failed")
        self.committed = True


class FakeUnitOfWorkFactory:
    def __init__(self, unit_of_work: FakeUnitOfWork) -> None:
        self.unit_of_work = unit_of_work
        self.calls = 0

    def __call__(self) -> FakeUnitOfWork:
        self.calls += 1
        return self.unit_of_work


class FakeUseCase:
    def __init__(
        self,
        results: list[int],
        *,
        error: BaseException | None = None,
    ) -> None:
        self.results = results
        self.error = error
        self.calls: list[datetime | None] = []

    def execute(self, *, now: datetime | None = None) -> int:
        self.calls.append(now)
        if self.results:
            return self.results.pop(0)
        if self.error is not None:
            raise self.error
        raise AssertionError("FakeUseCase received an unexpected call.")


class ReservationExpirationConfigTests(unittest.TestCase):
    def test_defaults_are_optional_and_disabled(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings(_env_file=None)

        expiration = expiration_settings_from_settings(settings)
        self.assertFalse(expiration.enabled)
        self.assertEqual(expiration.interval_seconds, 60)
        self.assertEqual(expiration.batch_size, 1_000)
        self.assertEqual(expiration.max_batches, 10)
        self.assertIsNone(expiration.max_run_seconds)

    def test_environment_values_override_job_defaults(self) -> None:
        with patch.dict(
            os.environ,
            {
                "RESERVATION_EXPIRATION_ENABLED": "true",
                "RESERVATION_EXPIRATION_INTERVAL_SECONDS": "30",
                "RESERVATION_EXPIRATION_BATCH_SIZE": "250",
                "RESERVATION_EXPIRATION_MAX_BATCHES": "4",
                "RESERVATION_EXPIRATION_MAX_RUN_SECONDS": "15",
            },
            clear=True,
        ):
            settings = Settings(_env_file=None)

        expiration = expiration_settings_from_settings(settings)
        self.assertTrue(expiration.enabled)
        self.assertEqual(expiration.interval_seconds, 30)
        self.assertEqual(expiration.batch_size, 250)
        self.assertEqual(expiration.max_batches, 4)
        self.assertEqual(expiration.max_run_seconds, 15)

    def test_explicit_boolean_parser_accepts_only_true_or_false(self) -> None:
        with patch.dict(
            os.environ,
            {"RESERVATION_EXPIRATION_ENABLED": "FALSE"},
            clear=True,
        ):
            self.assertFalse(Settings(_env_file=None).reservation_expiration_enabled)

        for invalid in ("1", "0", "yes", "no", "on", "off", ""):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValidationError):
                    Settings(
                        _env_file=None,
                        reservation_expiration_enabled=invalid,
                    )

    def test_invalid_limits_fail_explicitly(self) -> None:
        invalid_settings = [
            {"reservation_expiration_interval_seconds": 0},
            {"reservation_expiration_interval_seconds": 86_401},
            {"reservation_expiration_interval_seconds": 90},
            {"reservation_expiration_batch_size": 0},
            {"reservation_expiration_batch_size": 10_001},
            {"reservation_expiration_max_batches": 0},
            {"reservation_expiration_max_batches": 1_001},
            {"reservation_expiration_max_run_seconds": 0},
            {"reservation_expiration_max_run_seconds": 86_401},
        ]
        for kwargs in invalid_settings:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValidationError):
                    Settings(_env_file=None, **kwargs)

        invalid_dataclass = [
            {"enabled": False, "interval_seconds": 0},
            {"enabled": False, "interval_seconds": 90},
            {"enabled": False, "batch_size": 0},
            {"enabled": False, "max_batches": 0},
            {"enabled": False, "max_run_seconds": 0},
            {"enabled": False, "batch_size": True},
            {"enabled": "false"},
        ]
        for kwargs in invalid_dataclass:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    ReservationExpirationSettings(**kwargs)


class ReleaseExpiredReservationsUseCaseTests(unittest.TestCase):
    def test_uses_normalized_utc_now_limit_and_commits(self) -> None:
        unit_of_work = FakeUnitOfWork(released=3)
        factory = FakeUnitOfWorkFactory(unit_of_work)
        naive_now = datetime(2026, 12, 23, 12, 0, 0)
        use_case = ReleaseExpiredReservations(
            factory,
            batch_size=25,
            clock=lambda: naive_now,
        )

        released = use_case.execute()

        self.assertEqual(released, 3)
        self.assertTrue(unit_of_work.committed)
        self.assertEqual(factory.calls, 1)
        self.assertEqual(len(unit_of_work.calls), 1)
        passed_now, passed_limit = unit_of_work.calls[0]
        self.assertEqual(passed_now, datetime(2026, 12, 23, 12, 0, tzinfo=UTC))
        self.assertEqual(passed_now.utcoffset(), timedelta(0))
        self.assertEqual(passed_limit, 25)

    def test_aware_clock_is_converted_to_utc(self) -> None:
        unit_of_work = FakeUnitOfWork(released=1)
        offset_clock = datetime(
            2026,
            12,
            23,
            7,
            0,
            tzinfo=timezone(timedelta(hours=-5)),
        )
        use_case = ReleaseExpiredReservations(
            FakeUnitOfWorkFactory(unit_of_work),
            batch_size=10,
            clock=lambda: offset_clock,
        )

        use_case.execute()

        passed_now, _ = unit_of_work.calls[0]
        self.assertEqual(passed_now, datetime(2026, 12, 23, 12, 0, tzinfo=UTC))

    def test_explicit_now_is_used_and_normalized(self) -> None:
        unit_of_work = FakeUnitOfWork(released=0)
        use_case = ReleaseExpiredReservations(
            FakeUnitOfWorkFactory(unit_of_work),
            batch_size=10,
            clock=lambda: (_ for _ in ()).throw(AssertionError("clock unused")),
        )

        use_case.execute(now=datetime(2026, 12, 23, 12, 0))

        passed_now, _ = unit_of_work.calls[0]
        self.assertEqual(passed_now, datetime(2026, 12, 23, 12, 0, tzinfo=UTC))

    def test_invalid_batch_size_is_rejected(self) -> None:
        factory = FakeUnitOfWorkFactory(FakeUnitOfWork())
        for invalid in (0, -1, True, "10"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    ReleaseExpiredReservations(factory, batch_size=invalid)

    def test_release_failure_rolls_back_and_does_not_commit(self) -> None:
        unit_of_work = FakeUnitOfWork(fail_release=True)
        use_case = ReleaseExpiredReservations(
            FakeUnitOfWorkFactory(unit_of_work),
            batch_size=10,
        )

        with self.assertRaisesRegex(RuntimeError, "release failed"):
            use_case.execute()

        self.assertFalse(unit_of_work.committed)
        self.assertTrue(unit_of_work.rolled_back)

    def test_commit_failure_rolls_back(self) -> None:
        unit_of_work = FakeUnitOfWork(fail_commit=True)
        use_case = ReleaseExpiredReservations(
            FakeUnitOfWorkFactory(unit_of_work),
            batch_size=10,
        )

        with self.assertRaisesRegex(RuntimeError, "commit failed"):
            use_case.execute()

        self.assertTrue(unit_of_work.rolled_back)


class ReleaseExpiredReservationsJobTests(unittest.TestCase):
    def make_logger(self) -> logging.Logger:
        logger = logging.getLogger(f"expiration-test-{uuid4().hex}")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        return logger

    def test_disabled_job_does_not_call_use_case(self) -> None:
        use_case = FakeUseCase([])
        logger = self.make_logger()
        now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=ReservationExpirationSettings(enabled=False),
            clock=lambda: now,
            logger=logger,
        )

        with self.assertLogs(logger, level="INFO") as logs:
            result = job.run_once()

        self.assertEqual(result.outcome, ExpirationRunOutcome.DISABLED)
        self.assertEqual(result.released, 0)
        self.assertEqual(result.batches, 0)
        self.assertEqual(use_case.calls, [])
        self.assertIn("reservation_expiration_run_disabled", "\n".join(logs.output))

    def test_disabled_entry_point_does_not_create_engine(self) -> None:
        with patch.object(
            job_module, "create_database_engine"
        ) as create_engine:
            result = run_expiration_once(
                expiration_settings=ReservationExpirationSettings(enabled=False),
                database_url="postgresql+psycopg://user:pass@localhost:5432/db",
            )

        create_engine.assert_not_called()
        self.assertEqual(result.outcome, ExpirationRunOutcome.DISABLED)

    def test_empty_batch_finishes_without_expired(self) -> None:
        use_case = FakeUseCase([0])
        now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=ReservationExpirationSettings(
                enabled=True, batch_size=100, max_batches=10
            ),
            clock=lambda: now,
            logger=self.make_logger(),
        )

        result = job.run_once()

        self.assertEqual(result.outcome, ExpirationRunOutcome.NO_EXPIRED)
        self.assertEqual(result.released, 0)
        self.assertEqual(result.batches, 1)
        self.assertEqual(use_case.calls, [now])

    def test_partial_and_full_batches_until_empty_exhaust_backlog(self) -> None:
        use_case = FakeUseCase([100, 40, 0])
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=ReservationExpirationSettings(
                enabled=True, batch_size=100, max_batches=10
            ),
            clock=lambda: datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            logger=self.make_logger(),
        )

        result = job.run_once()

        self.assertEqual(result.outcome, ExpirationRunOutcome.BACKLOG_EXHAUSTED)
        self.assertEqual(result.released, 140)
        self.assertEqual(result.batches, 3)

    def test_max_batches_is_respected(self) -> None:
        use_case = FakeUseCase([100, 100, 100])
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=ReservationExpirationSettings(
                enabled=True, batch_size=100, max_batches=3
            ),
            clock=lambda: datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            logger=self.make_logger(),
        )

        result = job.run_once()

        self.assertEqual(result.outcome, ExpirationRunOutcome.MAX_BATCHES_REACHED)
        self.assertEqual(result.released, 300)
        self.assertEqual(result.batches, 3)
        self.assertEqual(len(use_case.calls), 3)

    def test_max_run_seconds_stops_before_next_batch(self) -> None:
        use_case = FakeUseCase([10])
        monotonic_values = iter([0.0, 0.0, 3.0, 3.0])
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=ReservationExpirationSettings(
                enabled=True,
                batch_size=10,
                max_batches=10,
                max_run_seconds=2,
            ),
            clock=lambda: datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            monotonic=lambda: next(monotonic_values),
            logger=self.make_logger(),
        )

        result = job.run_once()

        self.assertEqual(
            result.outcome, ExpirationRunOutcome.MAX_RUN_SECONDS_REACHED
        )
        self.assertEqual(result.released, 10)
        self.assertEqual(result.batches, 1)
        self.assertEqual(len(use_case.calls), 1)

    def test_failure_stops_run_and_hides_internal_details(self) -> None:
        use_case = FakeUseCase(
            [5],
            error=RuntimeError(
                "SELECT * FROM reservations WHERE password='secret'; details"
            ),
        )
        logger = self.make_logger()
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=ReservationExpirationSettings(
                enabled=True, batch_size=100, max_batches=5
            ),
            clock=lambda: datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            monotonic=lambda: 0.0,
            logger=logger,
        )

        with self.assertLogs(logger, level="INFO") as logs:
            result = job.run_once()

        output = "\n".join(logs.output)
        self.assertEqual(result.outcome, ExpirationRunOutcome.FAILED)
        self.assertEqual(result.released, 5)
        self.assertEqual(result.batches, 1)
        self.assertEqual(result.error_code, "unexpected_error")
        self.assertIn("error_code=unexpected_error", output)
        self.assertNotIn("SELECT", output)
        self.assertNotIn("password", output)
        self.assertNotIn("secret", output)

    def test_sqlalchemy_failure_is_normalized(self) -> None:
        use_case = FakeUseCase([], error=SQLAlchemyError("internal SQL"))
        logger = self.make_logger()
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=ReservationExpirationSettings(enabled=True),
            clock=lambda: datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            logger=logger,
        )

        with self.assertLogs(logger, level="INFO"):
            result = job.run_once()

        self.assertEqual(result.outcome, ExpirationRunOutcome.FAILED)
        self.assertEqual(result.error_code, "persistence_error")
        self.assertEqual(result.batches, 0)

    def test_worker_waits_interval_between_runs_and_stops(self) -> None:
        use_case = FakeUseCase([0])
        logger = self.make_logger()
        stop_event = Event()
        sleeps: list[float] = []

        def sleeper(seconds: float) -> None:
            sleeps.append(seconds)
            stop_event.set()

        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=ReservationExpirationSettings(
                enabled=True, interval_seconds=15
            ),
            clock=lambda: datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            logger=logger,
        )

        with self.assertLogs(logger, level="INFO"):
            job.run_forever(sleeper=sleeper, stop_event=stop_event)

        self.assertEqual(sleeps, [15])
        self.assertEqual(len(use_case.calls), 1)

    def test_disabled_worker_returns_without_waiting_or_working(self) -> None:
        use_case = FakeUseCase([])
        sleeps: list[float] = []
        logger = self.make_logger()
        job = ReleaseExpiredReservationsJob(
            use_case,
            settings=ReservationExpirationSettings(enabled=False),
            logger=logger,
        )

        with self.assertLogs(logger, level="INFO"):
            job.run_forever(sleeper=sleeps.append)

        self.assertEqual(sleeps, [])
        self.assertEqual(use_case.calls, [])

    def test_scheduled_invocation_gate_uses_base_minute_cadence(self) -> None:
        base = datetime.fromtimestamp(
            (int(datetime(2026, 12, 23, 12, 0, tzinfo=UTC).timestamp()) // 120)
            * 120,
            tz=UTC,
        )
        self.assertTrue(
            is_scheduled_invocation_due(
                scheduled_at=base, interval_seconds=60
            )
        )
        self.assertTrue(
            is_scheduled_invocation_due(
                scheduled_at=base + timedelta(seconds=60),
                interval_seconds=60,
            )
        )
        self.assertTrue(
            is_scheduled_invocation_due(
                scheduled_at=base, interval_seconds=120
            )
        )
        self.assertFalse(
            is_scheduled_invocation_due(
                scheduled_at=base + timedelta(seconds=60),
                interval_seconds=120,
            )
        )
        self.assertTrue(
            is_scheduled_invocation_due(
                scheduled_at=base + timedelta(seconds=120),
                interval_seconds=120,
            )
        )

    def test_scheduled_event_skips_when_interval_not_due(self) -> None:
        base = datetime.fromtimestamp(
            (int(datetime(2026, 12, 23, 12, 0, tzinfo=UTC).timestamp()) // 120)
            * 120,
            tz=UTC,
        )
        not_due = base + timedelta(seconds=60)
        logger = self.make_logger()

        def factory_should_not_run():
            raise AssertionError("Unit of work factory must not be called.")

        with self.assertLogs(logger, level="INFO") as logs:
            result = handle_scheduled_event(
                {"time": not_due.isoformat()},
                expiration_settings=ReservationExpirationSettings(
                    enabled=True, interval_seconds=120
                ),
                unit_of_work_factory=factory_should_not_run,
                clock=lambda: not_due,
                logger=logger,
            )

        self.assertEqual(result.outcome, ExpirationRunOutcome.SKIPPED_INTERVAL)
        self.assertEqual(result.released, 0)
        self.assertIn(
            "reservation_expiration_invocation_skipped", "\n".join(logs.output)
        )

    def test_scheduled_event_runs_when_due(self) -> None:
        due = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
        unit_of_work = FakeUnitOfWork(released=2)
        logger = self.make_logger()
        result = handle_scheduled_event(
            {"time": due.isoformat()},
            expiration_settings=ReservationExpirationSettings(
                enabled=True,
                interval_seconds=60,
                batch_size=10,
                max_batches=1,
            ),
            unit_of_work_factory=FakeUnitOfWorkFactory(unit_of_work),
            clock=lambda: due,
            logger=logger,
        )

        self.assertEqual(result.outcome, ExpirationRunOutcome.MAX_BATCHES_REACHED)
        self.assertEqual(result.released, 2)
        self.assertEqual(result.batches, 1)
        self.assertTrue(unit_of_work.committed)

    def test_scheduled_event_enabled_requires_database_configuration(self) -> None:
        due = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
        with self.assertRaisesRegex(RuntimeError, "DATABASE_URL"):
            handle_scheduled_event(
                {"time": due.isoformat()},
                expiration_settings=ReservationExpirationSettings(enabled=True),
                clock=lambda: due,
                logger=self.make_logger(),
            )

    def test_handler_disabled_returns_dict_without_engine(self) -> None:
        settings = Settings(_env_file=None)
        expiration = ReservationExpirationSettings(enabled=False)
        with (
            patch.object(
                job_module,
                "load_job_configuration",
                return_value=(settings, expiration),
            ),
            patch.object(job_module, "create_database_engine") as create_engine,
        ):
            payload = handler(None)

        create_engine.assert_not_called()
        self.assertEqual(payload["outcome"], "disabled")
        self.assertEqual(payload["released"], 0)
        self.assertIsInstance(payload["effective_at"], str)

    def test_result_serialization_omits_absent_error_code(self) -> None:
        result = ExpirationRunResult(
            outcome=ExpirationRunOutcome.NO_EXPIRED,
            released=0,
            batches=1,
            effective_at=datetime(2026, 12, 23, 12, 0, tzinfo=UTC),
            duration_seconds=0.1234567,
        )

        payload = result.to_dict()

        self.assertEqual(payload["outcome"], "no_expired")
        self.assertEqual(payload["effective_at"], "2026-12-23T12:00:00Z")
        self.assertNotIn("error_code", payload)


if __name__ == "__main__":
    unittest.main()
