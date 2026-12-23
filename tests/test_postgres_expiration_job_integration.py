import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update as sql_update

from app.application.ports.reservation_ports import (
    ReservationRequestOperation,
    ReservationRequestOutcome,
)
from app.application.use_cases.release_expired_reservations_use_case import (
    ReleaseExpiredReservations,
)
from app.domain.entities.reservation import ReservationState
from app.infrastructure.config.auth import AuthSettings
from app.infrastructure.config.config import Settings, settings
from app.infrastructure.config.database import parse_database_url
from app.infrastructure.config.reservation import ReservationExpirationSettings
from app.infrastructure.jobs.release_expired_reservations import (
    ExpirationRunOutcome,
    ReleaseExpiredReservationsJob,
    expiration_settings_from_settings,
    handle_scheduled_event,
)
from app.infrastructure.persistence.models import (
    EventModel,
    ReservationModel,
    ReservationRequestModel,
    SeatModel,
    StadiumModel,
    TribuneModel,
    UserModel,
)
from app.infrastructure.persistence.reservation_unit_of_work import (
    SqlAlchemyReservationUnitOfWorkFactory,
)
from app.main import create_app

_TEST_DATABASE_URL = settings.postgres_test_database_url


@unittest.skipUnless(
    _TEST_DATABASE_URL,
    "Set POSTGRES_TEST_DATABASE_URL to an isolated database ending in _test.",
)
class PostgreSQLExpirationJobIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        assert _TEST_DATABASE_URL is not None
        cls.database_url = parse_database_url(
            _TEST_DATABASE_URL.get_secret_value()
        )
        if not cls.database_url.database or not cls.database_url.database.endswith(
            "_test"
        ):
            raise RuntimeError(
                "POSTGRES_TEST_DATABASE_URL must target a database ending in _test."
            )

        alembic_config = Config("alembic.ini")
        alembic_config.attributes["database_url"] = cls.database_url
        command.upgrade(alembic_config, "head")

        cls.auth_settings = AuthSettings(
            jwt_signing_key="integration-test-signing-key-at-least-32-bytes",
        )
        cls.app = create_app(
            auth_settings=cls.auth_settings,
            database_url=cls.database_url,
        )
        cls.session_factory = cls.app.state.session_factory

    @classmethod
    def tearDownClass(cls) -> None:
        cls.app.state.engine.dispose()

    def setUp(self) -> None:
        self.client = TestClient(self.app)
        self.user_ids: list[UUID] = []
        self.stadium_ids: list[UUID] = []
        self.tribune_ids: list[UUID] = []
        self.seat_ids: list[UUID] = []
        self.event_ids: list[UUID] = []

    def tearDown(self) -> None:
        self.client.close()
        with self.session_factory() as session, session.begin():
            if self.event_ids:
                session.execute(
                    delete(ReservationModel).where(
                        ReservationModel.event_id.in_(self.event_ids)
                    )
                )
            if self.user_ids:
                session.execute(
                    delete(ReservationRequestModel).where(
                        ReservationRequestModel.user_id.in_(self.user_ids),
                        ReservationRequestModel.target_request_id.is_not(None),
                    )
                )
                session.execute(
                    delete(ReservationRequestModel).where(
                        ReservationRequestModel.user_id.in_(self.user_ids)
                    )
                )
            if self.event_ids:
                session.execute(
                    delete(EventModel).where(EventModel.id.in_(self.event_ids))
                )
            if self.seat_ids:
                session.execute(
                    delete(SeatModel).where(SeatModel.id.in_(self.seat_ids))
                )
            if self.tribune_ids:
                session.execute(
                    delete(TribuneModel).where(
                        TribuneModel.id.in_(self.tribune_ids)
                    )
                )
            if self.stadium_ids:
                session.execute(
                    delete(StadiumModel).where(
                        StadiumModel.id.in_(self.stadium_ids)
                    )
                )
            if self.user_ids:
                session.execute(
                    delete(UserModel).where(UserModel.id.in_(self.user_ids))
                )

    def create_catalog(
        self,
        *,
        seat_count: int = 3,
        starts_at: datetime | None = None,
    ) -> dict[str, object]:
        now = datetime.now(UTC)
        stadium_id = uuid4()
        tribune_id = uuid4()
        event_id = uuid4()
        seat_ids = [uuid4() for _ in range(seat_count)]

        with self.session_factory() as session, session.begin():
            session.add(StadiumModel(id=stadium_id, name="Test Stadium"))
            session.flush()
            session.add(
                TribuneModel(
                    id=tribune_id,
                    stadium_id=stadium_id,
                    name="Tribuna Norte",
                )
            )
            session.flush()
            session.add_all(
                [
                    SeatModel(
                        id=seat_id,
                        tribune_id=tribune_id,
                        stadium_id=stadium_id,
                        row_label=f"R{index}",
                        seat_number=1,
                    )
                    for index, seat_id in enumerate(seat_ids)
                ]
            )
            session.add(
                EventModel(
                    id=event_id,
                    stadium_id=stadium_id,
                    name="Integration Test Event",
                    starts_at=(
                        starts_at
                        if starts_at is not None
                        else now + timedelta(days=1)
                    ),
                )
            )

        self.stadium_ids.append(stadium_id)
        self.tribune_ids.append(tribune_id)
        self.seat_ids.extend(seat_ids)
        self.event_ids.append(event_id)
        return {
            "stadium_id": stadium_id,
            "tribune_id": tribune_id,
            "event_id": event_id,
            "seat_ids": seat_ids,
        }

    def signup(self, label: str = "user") -> tuple[str, UUID]:
        email = f"{label}-{uuid4().hex}@example.com"
        response = self.client.post(
            "/v1/users",
            json={
                "email": email,
                "password": "integration-test-password-123",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        token = response.json()["access_token"]
        me = self.client.get(
            "/v1/users/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(me.status_code, 200, me.text)
        user_id = UUID(me.json()["id"])
        self.user_ids.append(user_id)
        return token, user_id

    def reserve(
        self,
        token: str,
        event_id: UUID,
        seat_ids: list[UUID],
        idempotency_key: str,
        client: TestClient | None = None,
    ):
        active_client = client or self.client
        return active_client.post(
            "/v1/reservations",
            json={
                "event_id": str(event_id),
                "seat_ids": [str(seat_id) for seat_id in seat_ids],
            },
            headers={
                "Authorization": f"Bearer {token}",
                "Idempotency-Key": idempotency_key,
            },
        )

    def confirm(
        self,
        token: str,
        reservation_id: UUID | str,
        idempotency_key: str,
        client: TestClient | None = None,
    ):
        active_client = client or self.client
        return active_client.post(
            "/v1/purchases",
            json={"reservation_id": str(reservation_id)},
            headers={
                "Authorization": f"Bearer {token}",
                "Idempotency-Key": idempotency_key,
            },
        )

    def insert_reservations(
        self,
        *,
        user_id: UUID,
        event_id: UUID,
        rows: list[tuple[UUID, ReservationState, datetime | None]],
        created_at: datetime | None = None,
        request_id: UUID | None = None,
        idempotency_key: str | None = None,
    ) -> UUID:
        request_id = request_id or uuid4()
        timestamp = created_at or (datetime.now(UTC) - timedelta(hours=1))
        with self.session_factory() as session, session.begin():
            session.add(
                ReservationRequestModel(
                    id=request_id,
                    user_id=user_id,
                    operation=ReservationRequestOperation.CREATE_RESERVATION,
                    idempotency_key=(
                        idempotency_key or f"seed-{uuid4().hex}"
                    ),
                    request_hash="seed-hash",
                    outcome=ReservationRequestOutcome.SUCCEEDED,
                    response_status=201,
                    response_payload={},
                    event_id=event_id,
                    target_request_id=None,
                    created_at=timestamp,
                )
            )
            session.flush()
            session.add_all(
                [
                    ReservationModel(
                        id=uuid4(),
                        reservation_request_id=request_id,
                        event_id=event_id,
                        seat_id=seat_id,
                        state=state,
                        expires_at=expires_at,
                        created_at=timestamp,
                        updated_at=timestamp,
                    )
                    for seat_id, state, expires_at in rows
                ]
            )
        return request_id

    def make_job_from_settings(
        self,
        expiration_settings: ReservationExpirationSettings,
        *,
        clock=None,
    ) -> ReleaseExpiredReservationsJob:
        active_clock = clock or (lambda: datetime.now(UTC))
        unit_of_work_factory = SqlAlchemyReservationUnitOfWorkFactory(
            self.session_factory
        )
        use_case = ReleaseExpiredReservations(
            unit_of_work_factory,
            batch_size=expiration_settings.batch_size,
            clock=active_clock,
        )
        return ReleaseExpiredReservationsJob(
            use_case,
            settings=expiration_settings,
            clock=active_clock,
        )

    def make_job(
        self,
        *,
        enabled: bool = True,
        interval_seconds: int = 60,
        batch_size: int = 1_000,
        max_batches: int = 10,
        max_run_seconds: int | None = None,
        clock=None,
    ) -> ReleaseExpiredReservationsJob:
        return self.make_job_from_settings(
            ReservationExpirationSettings(
                enabled=enabled,
                interval_seconds=interval_seconds,
                batch_size=batch_size,
                max_batches=max_batches,
                max_run_seconds=max_run_seconds,
            ),
            clock=clock,
        )

    def fetch_rows(self, event_id: UUID) -> dict[UUID, ReservationModel]:
        with self.session_factory() as session:
            rows = list(
                session.scalars(
                    select(ReservationModel).where(
                        ReservationModel.event_id == event_id
                    )
                ).all()
            )
        return {row.seat_id: row for row in rows}

    def count_states(self, event_id: UUID) -> dict[ReservationState, int]:
        with self.session_factory() as session:
            rows = session.execute(
                select(
                    ReservationModel.state,
                    func.count(),
                )
                .where(ReservationModel.event_id == event_id)
                .group_by(ReservationModel.state)
            ).all()
        return {ReservationState(state): count for state, count in rows}

    def test_job_releases_only_expired_held_rows(self) -> None:
        catalog = self.create_catalog(seat_count=6)
        _, user_id = self.signup("job-mixed")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        now = datetime.now(UTC).replace(microsecond=0)
        initial_updated_at = now - timedelta(hours=1)
        self.insert_reservations(
            user_id=user_id,
            event_id=event_id,
            created_at=initial_updated_at,
            rows=[
                (seats[0], ReservationState.HELD, now - timedelta(seconds=60)),
                (seats[1], ReservationState.HELD, now),
                (seats[2], ReservationState.HELD, now + timedelta(seconds=60)),
                (seats[3], ReservationState.SOLD, now - timedelta(seconds=60)),
                (seats[4], ReservationState.RELEASED, now - timedelta(seconds=60)),
                (seats[5], ReservationState.HELD, None),
            ],
        )

        job = self.make_job(
            clock=lambda: now,
            batch_size=100,
            max_batches=10,
        )
        result = job.run_once()

        self.assertEqual(result.outcome, ExpirationRunOutcome.BACKLOG_EXHAUSTED)
        self.assertEqual(result.released, 2)
        self.assertEqual(result.batches, 2)
        rows = self.fetch_rows(event_id)
        expected_states = [
            ReservationState.RELEASED,
            ReservationState.RELEASED,
            ReservationState.HELD,
            ReservationState.SOLD,
            ReservationState.RELEASED,
            ReservationState.HELD,
        ]
        for index, expected_state in enumerate(expected_states):
            with self.subTest(seat=index):
                row = rows[seats[index]]
                self.assertEqual(row.state, expected_state)
                if index in (0, 1):
                    self.assertEqual(row.updated_at, now)
                else:
                    self.assertEqual(row.updated_at, initial_updated_at)
                if index == 5:
                    self.assertIsNone(row.expires_at)
                elif index == 2:
                    self.assertEqual(
                        row.expires_at, now + timedelta(seconds=60)
                    )
                else:
                    self.assertLessEqual(row.expires_at, now)

    def test_batches_1500_rows_respects_limit_and_retries_are_idempotent(
        self,
    ) -> None:
        catalog = self.create_catalog(seat_count=1_500)
        _, user_id = self.signup("job-1500")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        now = datetime.now(UTC).replace(microsecond=0)
        self.insert_reservations(
            user_id=user_id,
            event_id=event_id,
            created_at=now - timedelta(hours=1),
            rows=[
                (seat_id, ReservationState.HELD, now - timedelta(seconds=1))
                for seat_id in seats
            ],
        )

        first_job = self.make_job(
            clock=lambda: now,
            batch_size=1_000,
            max_batches=1,
        )
        first = first_job.run_once()
        self.assertEqual(first.outcome, ExpirationRunOutcome.MAX_BATCHES_REACHED)
        self.assertEqual(first.released, 1_000)
        self.assertEqual(first.batches, 1)
        self.assertEqual(
            self.count_states(event_id),
            {
                ReservationState.RELEASED: 1_000,
                ReservationState.HELD: 500,
            },
        )

        second_job = self.make_job(
            clock=lambda: now,
            batch_size=1_000,
            max_batches=10,
        )
        second = second_job.run_once()
        self.assertEqual(second.outcome, ExpirationRunOutcome.BACKLOG_EXHAUSTED)
        self.assertEqual(second.released, 500)
        self.assertEqual(second.batches, 2)
        self.assertEqual(
            self.count_states(event_id),
            {ReservationState.RELEASED: 1_500},
        )

        retry = second_job.run_once()
        self.assertEqual(retry.outcome, ExpirationRunOutcome.NO_EXPIRED)
        self.assertEqual(retry.released, 0)
        self.assertEqual(retry.batches, 1)
        rows = self.fetch_rows(event_id)
        self.assertTrue(all(row.state is ReservationState.RELEASED for row in rows.values()))
        self.assertTrue(all(row.updated_at == now for row in rows.values()))

    def test_disabled_job_leaves_rows_untouched_and_enabled_releases(self) -> None:
        catalog = self.create_catalog(seat_count=1)
        _, user_id = self.signup("job-toggle")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        now = datetime.now(UTC).replace(microsecond=0)
        self.insert_reservations(
            user_id=user_id,
            event_id=event_id,
            rows=[
                (seats[0], ReservationState.HELD, now - timedelta(seconds=1))
            ],
        )

        disabled = self.make_job(enabled=False, clock=lambda: now).run_once()
        self.assertEqual(disabled.outcome, ExpirationRunOutcome.DISABLED)
        self.assertEqual(disabled.released, 0)
        self.assertEqual(
            self.fetch_rows(event_id)[seats[0]].state,
            ReservationState.HELD,
        )

        enabled = self.make_job(enabled=True, clock=lambda: now).run_once()
        self.assertEqual(enabled.outcome, ExpirationRunOutcome.BACKLOG_EXHAUSTED)
        self.assertEqual(enabled.released, 1)
        self.assertEqual(
            self.fetch_rows(event_id)[seats[0]].state,
            ReservationState.RELEASED,
        )

    def test_environment_configuration_controls_enabled_and_interval(self) -> None:
        catalog = self.create_catalog(seat_count=1)
        _, user_id = self.signup("job-env")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        base = datetime.fromtimestamp(
            (int(datetime.now(UTC).timestamp()) // 120) * 120,
            tz=UTC,
        )
        self.insert_reservations(
            user_id=user_id,
            event_id=event_id,
            created_at=base - timedelta(hours=1),
            rows=[
                (
                    seats[0],
                    ReservationState.HELD,
                    base - timedelta(seconds=1),
                )
            ],
        )

        with patch.dict(
            os.environ,
            {
                "RESERVATION_EXPIRATION_ENABLED": "false",
                "RESERVATION_EXPIRATION_INTERVAL_SECONDS": "120",
                "RESERVATION_EXPIRATION_BATCH_SIZE": "100",
                "RESERVATION_EXPIRATION_MAX_BATCHES": "2",
            },
            clear=True,
        ):
            disabled_settings = expiration_settings_from_settings(
                Settings(_env_file=None)
            )
        self.assertFalse(disabled_settings.enabled)
        self.assertEqual(disabled_settings.interval_seconds, 120)
        disabled_result = self.make_job_from_settings(
            disabled_settings, clock=lambda: base
        ).run_once()
        self.assertEqual(disabled_result.outcome, ExpirationRunOutcome.DISABLED)
        self.assertEqual(
            self.fetch_rows(event_id)[seats[0]].state,
            ReservationState.HELD,
        )

        with patch.dict(
            os.environ,
            {
                "RESERVATION_EXPIRATION_ENABLED": "true",
                "RESERVATION_EXPIRATION_INTERVAL_SECONDS": "120",
                "RESERVATION_EXPIRATION_BATCH_SIZE": "100",
                "RESERVATION_EXPIRATION_MAX_BATCHES": "2",
            },
            clear=True,
        ):
            enabled_settings = expiration_settings_from_settings(
                Settings(_env_file=None)
            )
        self.assertTrue(enabled_settings.enabled)
        self.assertEqual(enabled_settings.interval_seconds, 120)
        unit_of_work_factory = SqlAlchemyReservationUnitOfWorkFactory(
            self.session_factory
        )
        not_due = base + timedelta(seconds=60)
        skipped = handle_scheduled_event(
            {"time": not_due.isoformat()},
            expiration_settings=enabled_settings,
            unit_of_work_factory=unit_of_work_factory,
            clock=lambda: not_due,
        )
        self.assertEqual(skipped.outcome, ExpirationRunOutcome.SKIPPED_INTERVAL)
        self.assertEqual(
            self.fetch_rows(event_id)[seats[0]].state,
            ReservationState.HELD,
        )

        due = handle_scheduled_event(
            {"time": base.isoformat()},
            expiration_settings=enabled_settings,
            unit_of_work_factory=unit_of_work_factory,
            clock=lambda: base,
        )
        self.assertEqual(due.outcome, ExpirationRunOutcome.BACKLOG_EXHAUSTED)
        self.assertEqual(due.released, 1)
        self.assertEqual(
            self.fetch_rows(event_id)[seats[0]].state,
            ReservationState.RELEASED,
        )

    def test_rollback_leaves_no_partial_changes_and_retry_releases(self) -> None:
        catalog = self.create_catalog(seat_count=3)
        _, user_id = self.signup("job-rollback")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        now = datetime.now(UTC).replace(microsecond=0)
        initial_updated_at = now - timedelta(hours=1)
        self.insert_reservations(
            user_id=user_id,
            event_id=event_id,
            created_at=initial_updated_at,
            rows=[
                (seat_id, ReservationState.HELD, now - timedelta(seconds=1))
                for seat_id in seats
            ],
        )
        unit_of_work_factory = SqlAlchemyReservationUnitOfWorkFactory(
            self.session_factory
        )

        with self.assertRaisesRegex(RuntimeError, "forced failure"):
            with unit_of_work_factory() as uow:
                released = uow.release_expired_reservations(
                    now=now, limit=10
                )
                self.assertEqual(released, 3)
                raise RuntimeError("forced failure")

        rows = self.fetch_rows(event_id)
        self.assertTrue(
            all(row.state is ReservationState.HELD for row in rows.values())
        )
        self.assertTrue(
            all(row.updated_at == initial_updated_at for row in rows.values())
        )

        retry = self.make_job(clock=lambda: now).run_once()
        self.assertEqual(retry.released, 3)
        self.assertEqual(
            self.count_states(event_id),
            {ReservationState.RELEASED: 3},
        )

    def test_two_concurrent_jobs_release_each_row_once(self) -> None:
        catalog = self.create_catalog(seat_count=300)
        _, user_id = self.signup("job-concurrent")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        now = datetime.now(UTC).replace(microsecond=0)
        self.insert_reservations(
            user_id=user_id,
            event_id=event_id,
            rows=[
                (seat_id, ReservationState.HELD, now - timedelta(seconds=1))
                for seat_id in seats
            ],
        )
        barrier = Barrier(2)

        def run_job():
            job = self.make_job(
                clock=lambda: now,
                batch_size=50,
                max_batches=10,
            )
            barrier.wait(timeout=10)
            return job.run_once()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(run_job), executor.submit(run_job)]
            results = [future.result(timeout=30) for future in futures]

        self.assertEqual(sum(result.released for result in results), 300)
        self.assertTrue(
            all(
                result.outcome is not ExpirationRunOutcome.FAILED
                for result in results
            )
        )
        self.assertEqual(
            self.count_states(event_id),
            {ReservationState.RELEASED: 300},
        )
        rows = self.fetch_rows(event_id)
        self.assertTrue(all(row.updated_at == now for row in rows.values()))

    def test_confirmed_before_expiry_stays_sold_after_expiry(self) -> None:
        catalog = self.create_catalog(seat_count=1)
        token, _ = self.signup("job-sold")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        held = self.reserve(token, event_id, [seats[0]], "sold-hold")
        self.assertEqual(held.status_code, 201, held.text)
        reservation_id = UUID(held.json()["data"]["id"])
        expires_at = datetime.fromisoformat(
            held.json()["data"]["expires_at"].replace("Z", "+00:00")
        )
        confirmed = self.confirm(token, reservation_id, "sold-confirm")
        self.assertEqual(confirmed.status_code, 201, confirmed.text)

        job = self.make_job(
            clock=lambda: expires_at + timedelta(seconds=1),
        )
        result = job.run_once()

        self.assertEqual(result.released, 0)
        self.assertEqual(result.outcome, ExpirationRunOutcome.NO_EXPIRED)
        row = self.fetch_rows(event_id)[seats[0]]
        self.assertEqual(row.state, ReservationState.SOLD)

    def test_confirmation_after_expiry_is_rejected_then_job_releases(self) -> None:
        catalog = self.create_catalog(seat_count=1)
        token, _ = self.signup("job-after")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        held = self.reserve(token, event_id, [seats[0]], "after-hold")
        self.assertEqual(held.status_code, 201, held.text)
        reservation_id = UUID(held.json()["data"]["id"])
        now = datetime.now(UTC).replace(microsecond=0)
        with self.session_factory() as session, session.begin():
            session.execute(
                sql_update(ReservationModel)
                .where(
                    ReservationModel.reservation_request_id == reservation_id
                )
                .values(expires_at=now - timedelta(seconds=5))
            )

        rejected = self.confirm(token, reservation_id, "after-confirm")
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(
            rejected.json()["data"]["code"], "reservation_expired"
        )
        self.assertEqual(
            self.fetch_rows(event_id)[seats[0]].state,
            ReservationState.HELD,
        )

        result = self.make_job(clock=lambda: now).run_once()
        self.assertEqual(result.released, 1)
        self.assertEqual(
            self.fetch_rows(event_id)[seats[0]].state,
            ReservationState.RELEASED,
        )

        late = self.confirm(token, reservation_id, "after-confirm-late")
        self.assertEqual(late.status_code, 409, late.text)
        self.assertEqual(
            late.json()["data"]["code"], "reservation_not_active"
        )
        self.assertEqual(
            self.fetch_rows(event_id)[seats[0]].state,
            ReservationState.RELEASED,
        )

    def test_confirmation_racing_job_never_sells_expired_row(self) -> None:
        catalog = self.create_catalog(seat_count=1)
        token, _ = self.signup("job-race-confirm")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        held = self.reserve(token, event_id, [seats[0]], "race-confirm-hold")
        self.assertEqual(held.status_code, 201, held.text)
        reservation_id = UUID(held.json()["data"]["id"])
        now = datetime.now(UTC).replace(microsecond=0)
        with self.session_factory() as session, session.begin():
            session.execute(
                sql_update(ReservationModel)
                .where(
                    ReservationModel.reservation_request_id == reservation_id
                )
                .values(expires_at=now - timedelta(seconds=1))
            )
        barrier = Barrier(2)

        def confirm_worker():
            with TestClient(self.app) as client:
                barrier.wait(timeout=10)
                return self.confirm(
                    token, reservation_id, "race-confirm-key", client
                )

        def expire_worker():
            barrier.wait(timeout=10)
            job = self.make_job(clock=lambda: now)
            return job.run_once()

        with ThreadPoolExecutor(max_workers=2) as executor:
            confirm_future = executor.submit(confirm_worker)
            expire_future = executor.submit(expire_worker)
            confirm_response = confirm_future.result(timeout=20)
            expire_result = expire_future.result(timeout=20)

        self.assertEqual(confirm_response.status_code, 409, confirm_response.text)
        self.assertIn(
            confirm_response.json()["data"]["code"],
            ("reservation_expired", "reservation_not_active"),
        )
        self.assertIn(expire_result.released, (0, 1))
        row = self.fetch_rows(event_id)[seats[0]]
        self.assertIn(
            row.state, (ReservationState.HELD, ReservationState.RELEASED)
        )
        self.assertNotEqual(row.state, ReservationState.SOLD)

        second_run = self.make_job(clock=lambda: now).run_once()
        self.assertIn(second_run.released, (0, 1))
        self.assertEqual(
            self.fetch_rows(event_id)[seats[0]].state,
            ReservationState.RELEASED,
        )

    def test_concurrent_release_and_insert_on_same_seat(self) -> None:
        catalog = self.create_catalog(seat_count=1)
        token, _ = self.signup("job-race-seat")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)
        held = self.reserve(token, event_id, [seats[0]], "race-seat-old")
        self.assertEqual(held.status_code, 201, held.text)
        old_reservation_id = UUID(held.json()["data"]["id"])
        now = datetime.now(UTC).replace(microsecond=0)
        with self.session_factory() as session, session.begin():
            session.execute(
                sql_update(ReservationModel)
                .where(
                    ReservationModel.reservation_request_id
                    == old_reservation_id
                )
                .values(expires_at=now - timedelta(seconds=1))
            )
        barrier = Barrier(2)

        def release_worker():
            barrier.wait(timeout=10)
            job = self.make_job(clock=lambda: now)
            return job.run_once()

        def reserve_worker():
            with TestClient(self.app) as client:
                barrier.wait(timeout=10)
                return self.reserve(
                    token, event_id, [seats[0]], "race-seat-new", client
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            release_future = executor.submit(release_worker)
            reserve_future = executor.submit(reserve_worker)
            release_result = release_future.result(timeout=20)
            reserve_response = reserve_future.result(timeout=20)

        self.assertIn(release_result.released, (0, 1))
        self.assertEqual(reserve_response.status_code, 201, reserve_response.text)
        new_reservation_id = UUID(reserve_response.json()["data"]["id"])
        self.assertNotEqual(new_reservation_id, old_reservation_id)

        with self.session_factory() as session:
            rows = list(
                session.scalars(
                    select(ReservationModel).where(
                        ReservationModel.event_id == event_id,
                        ReservationModel.seat_id == seats[0],
                    )
                ).all()
            )
        self.assertEqual(len(rows), 2)
        by_request = {row.reservation_request_id: row for row in rows}
        self.assertEqual(
            by_request[old_reservation_id].state,
            ReservationState.RELEASED,
        )
        self.assertEqual(
            by_request[new_reservation_id].state,
            ReservationState.HELD,
        )
        active_count = sum(
            row.state in (ReservationState.HELD, ReservationState.SOLD)
            for row in rows
        )
        self.assertEqual(active_count, 1)


if __name__ == "__main__":
    unittest.main()
