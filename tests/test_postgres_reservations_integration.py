import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, or_, select, update as sql_update

from app.domain.entities.reservation import ReservationState
from app.infrastructure.config.auth import AuthSettings
from app.infrastructure.config.config import settings
from app.infrastructure.config.database import parse_database_url
from app.infrastructure.config.reservation import ReservationSettings
from app.infrastructure.persistence.models import (
    EventModel,
    ReservationModel,
    ReservationRequestModel,
    SeatModel,
    StadiumModel,
    TribuneModel,
    UserModel,
)
from app.main import create_app

_TEST_DATABASE_URL = settings.postgres_test_database_url


@unittest.skipUnless(
    _TEST_DATABASE_URL,
    "Set POSTGRES_TEST_DATABASE_URL to an isolated database ending in _test.",
)
class PostgreSQLReservationsIntegrationTests(unittest.TestCase):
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
            for index, seat_id in enumerate(seat_ids):
                session.add(
                    SeatModel(
                        id=seat_id,
                        tribune_id=tribune_id,
                        stadium_id=stadium_id,
                        row_label=chr(ord("A") + index),
                        seat_number=1,
                    )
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

    def create_other_stadium_seat(self) -> UUID:
        stadium_id = uuid4()
        tribune_id = uuid4()
        seat_id = uuid4()
        with self.session_factory() as session, session.begin():
            session.add(StadiumModel(id=stadium_id, name="Other Stadium"))
            session.flush()
            session.add(
                TribuneModel(
                    id=tribune_id,
                    stadium_id=stadium_id,
                    name="Other Tribune",
                )
            )
            session.flush()
            session.add(
                SeatModel(
                    id=seat_id,
                    tribune_id=tribune_id,
                    stadium_id=stadium_id,
                    row_label="Z",
                    seat_number=99,
                )
            )
        self.stadium_ids.append(stadium_id)
        self.tribune_ids.append(tribune_id)
        self.seat_ids.append(seat_id)
        return seat_id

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

    def list_purchases(self, token: str, client: TestClient | None = None):
        active_client = client or self.client
        return active_client.get(
            "/v1/purchases",
            headers={"Authorization": f"Bearer {token}"},
        )

    def assert_error(self, response, status_code: int, code: str) -> None:
        self.assertEqual(response.status_code, status_code, response.text)
        payload = response.json()
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["data"]["code"], code)
        self.assertIsInstance(payload["data"]["message"], str)

    def test_reservation_success_validation_and_catalog_errors(self) -> None:
        catalog = self.create_catalog(seat_count=3)
        token, _ = self.signup("reserve")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        assert isinstance(event_id, UUID)
        assert isinstance(seats, list)

        before = datetime.now(UTC)
        response = self.reserve(token, event_id, seats[:2], "reserve-success-1")
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertEqual(body["status"], "success")
        data = body["data"]
        reservation_id = UUID(data["id"])
        self.assertEqual(data["event_id"], str(event_id))
        self.assertEqual(data["seat_ids"], sorted(str(seat) for seat in seats[:2]))
        self.assertEqual(data["status"], "held")
        expires_at = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
        delta = expires_at - before
        self.assertGreaterEqual(delta.total_seconds(), 599)
        self.assertLessEqual(delta.total_seconds(), 605)

        with self.session_factory() as session:
            rows = list(
                session.scalars(
                    select(ReservationModel).where(
                        ReservationModel.reservation_request_id == reservation_id
                    )
                ).all()
            )
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row.state is ReservationState.HELD for row in rows))

        empty = self.client.post(
            "/v1/reservations",
            json={"event_id": str(event_id), "seat_ids": []},
            headers={
                "Authorization": f"Bearer {token}",
                "Idempotency-Key": "empty-seats",
            },
        )
        self.assert_error(empty, 422, "validation_error")

        duplicates = self.reserve(
            token, event_id, [seats[2], seats[2]], "duplicate-seats"
        )
        self.assert_error(duplicates, 422, "validation_error")

        too_many_catalog = self.create_catalog(seat_count=7)
        too_many = self.reserve(
            token,
            too_many_catalog["event_id"],
            too_many_catalog["seat_ids"],
            "too-many-seats",
        )
        self.assert_error(too_many, 422, "invalid_reservation_request")

        missing_key = self.client.post(
            "/v1/reservations",
            json={"event_id": str(event_id), "seat_ids": [str(seats[2])]},
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assert_error(missing_key, 422, "validation_error")

        blank_key = self.reserve(token, event_id, [seats[2]], "   ")
        self.assert_error(blank_key, 422, "invalid_idempotency_key")

        too_long_key = self.reserve(token, event_id, [seats[2]], "x" * 256)
        self.assert_error(too_long_key, 422, "validation_error")

        unauthenticated = self.client.post(
            "/v1/reservations",
            json={"event_id": str(event_id), "seat_ids": [str(seats[2])]},
            headers={"Idempotency-Key": "no-auth"},
        )
        self.assert_error(unauthenticated, 401, "authentication_required")

        unknown_event = self.reserve(
            token, uuid4(), [seats[2]], "unknown-event"
        )
        self.assert_error(unknown_event, 404, "event_not_found")

        unknown_seat = self.reserve(
            token, event_id, [uuid4()], "unknown-seat"
        )
        self.assert_error(unknown_seat, 404, "seat_not_found")

        foreign_seat = self.create_other_stadium_seat()
        mismatch = self.reserve(
            token, event_id, [foreign_seat], "foreign-seat"
        )
        self.assert_error(mismatch, 422, "seat_event_mismatch")

    def test_availability_conflict_rolls_back_all_seats_and_does_not_consume_key(
        self,
    ) -> None:
        catalog = self.create_catalog(seat_count=3)
        token_a, _ = self.signup("a")
        token_b, _ = self.signup("b")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]

        first = self.reserve(token_a, event_id, [seats[1]], "a-key")
        self.assertEqual(first.status_code, 201, first.text)

        conflict = self.reserve(
            token_b, event_id, [seats[0], seats[1]], "b-key"
        )
        self.assert_error(conflict, 409, "seat_unavailable")

        with self.session_factory() as session:
            seat_zero_active = session.scalar(
                select(func.count())
                .select_from(ReservationModel)
                .where(
                    ReservationModel.event_id == event_id,
                    ReservationModel.seat_id == seats[0],
                    ReservationModel.state.in_(
                        (ReservationState.HELD, ReservationState.SOLD)
                    ),
                )
            )
            request_rows = session.scalar(
                select(func.count())
                .select_from(ReservationRequestModel)
                .where(ReservationRequestModel.idempotency_key == "b-key")
            )
        self.assertEqual(seat_zero_active, 0)
        self.assertEqual(request_rows, 0)

        retry = self.reserve(token_b, event_id, [seats[0]], "b-key")
        self.assertEqual(retry.status_code, 201, retry.text)

    def test_idempotency_replay_conflict_and_scope_by_user_and_operation(
        self,
    ) -> None:
        catalog = self.create_catalog(seat_count=4)
        token_a, _ = self.signup("a")
        token_b, _ = self.signup("b")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]

        first = self.reserve(token_a, event_id, [seats[0]], "shared-key")
        self.assertEqual(first.status_code, 201, first.text)
        replay = self.reserve(token_a, event_id, [seats[0]], "shared-key")
        self.assertEqual(replay.status_code, first.status_code)
        self.assertEqual(replay.json(), first.json())

        different_body = self.reserve(
            token_a, event_id, [seats[1]], "shared-key"
        )
        self.assert_error(different_body, 409, "idempotency_conflict")

        other_user = self.reserve(token_b, event_id, [seats[1]], "shared-key")
        self.assertEqual(other_user.status_code, 201, other_user.text)
        self.assertNotEqual(
            other_user.json()["data"]["id"], first.json()["data"]["id"]
        )
        self.assertEqual(
            other_user.json()["data"]["seat_ids"], [str(seats[1])]
        )

        same_key_other_operation = self.confirm(
            token_a, first.json()["data"]["id"], "shared-key"
        )
        self.assertEqual(
            same_key_other_operation.status_code,
            201,
            same_key_other_operation.text,
        )
        self.assertEqual(
            same_key_other_operation.json()["data"]["status"], "sold"
        )

        with self.session_factory() as session:
            rows = list(
                session.scalars(
                    select(ReservationRequestModel).where(
                        ReservationRequestModel.idempotency_key == "shared-key"
                    )
                ).all()
            )
        self.assertEqual(len(rows), 3)

    def test_concurrent_same_seat_allows_only_one_active_reservation(self) -> None:
        catalog = self.create_catalog(seat_count=2)
        token_a, _ = self.signup("race-a")
        token_b, _ = self.signup("race-b")
        event_id = catalog["event_id"]
        seat_id = catalog["seat_ids"][0]
        barrier = Barrier(2)

        def attempt(token: str, key: str):
            with TestClient(self.app) as client:
                barrier.wait(timeout=10)
                return self.reserve(token, event_id, [seat_id], key, client)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(attempt, token_a, "race-key-a"),
                executor.submit(attempt, token_b, "race-key-b"),
            ]
            responses = [future.result(timeout=20) for future in futures]

        statuses = sorted(response.status_code for response in responses)
        self.assertEqual(statuses, [201, 409], [r.text for r in responses])
        failure = next(r for r in responses if r.status_code == 409)
        self.assert_error(failure, 409, "seat_unavailable")

        with self.session_factory() as session:
            active_count = session.scalar(
                select(func.count())
                .select_from(ReservationModel)
                .where(
                    ReservationModel.event_id == event_id,
                    ReservationModel.seat_id == seat_id,
                    ReservationModel.state.in_(
                        (ReservationState.HELD, ReservationState.SOLD)
                    ),
                )
            )
            total_count = session.scalar(
                select(func.count())
                .select_from(ReservationModel)
                .where(
                    ReservationModel.event_id == event_id,
                    ReservationModel.seat_id == seat_id,
                )
            )
        self.assertEqual(active_count, 1)
        self.assertEqual(total_count, 1)

    def test_concurrent_overlapping_seat_sets_are_all_or_nothing(self) -> None:
        catalog = self.create_catalog(seat_count=3)
        token_a, _ = self.signup("overlap-a")
        token_b, _ = self.signup("overlap-b")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        barrier = Barrier(2)

        def attempt(token: str, seat_ids: list[UUID], key: str):
            with TestClient(self.app) as client:
                barrier.wait(timeout=10)
                return self.reserve(token, event_id, seat_ids, key, client)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(
                    attempt, token_a, [seats[0], seats[1]], "overlap-key-a"
                ),
                executor.submit(
                    attempt, token_b, [seats[1], seats[2]], "overlap-key-b"
                ),
            ]
            responses = [future.result(timeout=20) for future in futures]

        statuses = sorted(response.status_code for response in responses)
        self.assertEqual(statuses, [201, 409], [r.text for r in responses])

        winner = next(r for r in responses if r.status_code == 201)
        winner_id = UUID(winner.json()["data"]["id"])
        with self.session_factory() as session:
            rows = list(
                session.scalars(
                    select(ReservationModel).where(
                        ReservationModel.event_id == event_id
                    )
                ).all()
            )
            request_count = session.scalar(
                select(func.count())
                .select_from(ReservationRequestModel)
                .where(ReservationRequestModel.event_id == event_id)
            )
        self.assertEqual(len(rows), 2)
        self.assertTrue(
            all(row.reservation_request_id == winner_id for row in rows)
        )
        self.assertEqual(request_count, 1)

    def test_concurrent_same_key_and_content_replays_single_success(self) -> None:
        catalog = self.create_catalog(seat_count=2)
        token, _ = self.signup("same-key")
        event_id = catalog["event_id"]
        seat_id = catalog["seat_ids"][0]
        barrier = Barrier(2)

        def attempt():
            with TestClient(self.app) as client:
                barrier.wait(timeout=10)
                return self.reserve(
                    token, event_id, [seat_id], "concurrent-key", client
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(attempt), executor.submit(attempt)]
            responses = [future.result(timeout=20) for future in futures]

        self.assertTrue(all(r.status_code == 201 for r in responses), [r.text for r in responses])
        self.assertEqual(responses[0].json(), responses[1].json())

        with self.session_factory() as session:
            request_count = session.scalar(
                select(func.count())
                .select_from(ReservationRequestModel)
                .where(
                    ReservationRequestModel.idempotency_key == "concurrent-key",
                )
            )
            reservation_count = session.scalar(
                select(func.count())
                .select_from(ReservationModel)
                .where(ReservationModel.event_id == event_id)
            )
        self.assertEqual(request_count, 1)
        self.assertEqual(reservation_count, 1)

    def test_expired_hold_is_released_on_new_reservation_and_confirm_rejects_expired(
        self,
    ) -> None:
        catalog = self.create_catalog(seat_count=2)
        token_a, _ = self.signup("expiry-a")
        token_b, _ = self.signup("expiry-b")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]

        held = self.reserve(token_a, event_id, [seats[0]], "expiry-a-key")
        self.assertEqual(held.status_code, 201, held.text)
        reservation_id = UUID(held.json()["data"]["id"])

        with self.session_factory() as session, session.begin():
            session.execute(
                sql_update(ReservationModel)
                .where(
                    ReservationModel.reservation_request_id == reservation_id
                )
                .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )

        expired_confirm = self.confirm(token_a, reservation_id, "expired-confirm")
        self.assert_error(expired_confirm, 409, "reservation_expired")

        with self.session_factory() as session:
            confirm_request_count = session.scalar(
                select(func.count())
                .select_from(ReservationRequestModel)
                .where(
                    ReservationRequestModel.idempotency_key == "expired-confirm"
                )
            )
            old_state = session.scalar(
                select(ReservationModel.state).where(
                    ReservationModel.reservation_request_id == reservation_id
                )
            )
        self.assertEqual(confirm_request_count, 0)
        self.assertEqual(old_state, ReservationState.HELD)

        with self.session_factory() as session, session.begin():
            session.execute(
                sql_update(ReservationModel)
                .where(
                    ReservationModel.reservation_request_id == reservation_id
                )
                .values(expires_at=datetime.now(UTC) + timedelta(minutes=5))
            )
        retried_confirm = self.confirm(
            token_a, reservation_id, "expired-confirm"
        )
        self.assertEqual(retried_confirm.status_code, 201, retried_confirm.text)

        second = self.reserve(token_b, event_id, [seats[1]], "expiry-b-key-1")
        self.assertEqual(second.status_code, 201, second.text)
        second_id = UUID(second.json()["data"]["id"])
        with self.session_factory() as session, session.begin():
            session.execute(
                sql_update(ReservationModel)
                .where(
                    ReservationModel.reservation_request_id == second_id
                )
                .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )

        reused = self.reserve(token_a, event_id, [seats[1]], "expiry-a-key-2")
        self.assertEqual(reused.status_code, 201, reused.text)
        with self.session_factory() as session:
            second_state = session.scalar(
                select(ReservationModel.state).where(
                    ReservationModel.reservation_request_id == second_id
                )
            )
        self.assertEqual(second_state, ReservationState.RELEASED)

        released_confirm = self.confirm(token_b, second_id, "released-confirm")
        self.assert_error(released_confirm, 409, "reservation_not_active")

        released_listing = self.list_purchases(token_b)
        self.assertEqual(released_listing.status_code, 200, released_listing.text)
        released_items = released_listing.json()["data"]
        self.assertEqual(len(released_items), 1)
        self.assertEqual(released_items[0]["id"], str(second_id))
        self.assertEqual(released_items[0]["status"], "released")
        self.assertNotIn("confirmed_at", released_items[0])

    def test_confirm_purchase_idempotency_ownership_and_listing(self) -> None:
        starts_at = datetime(2027, 1, 2, 18, 0, tzinfo=UTC)
        catalog = self.create_catalog(seat_count=4, starts_at=starts_at)
        token_a, _ = self.signup("buyer-a")
        token_b, _ = self.signup("buyer-b")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]

        held = self.reserve(token_a, event_id, [seats[1], seats[0]], "hold-a")
        self.assertEqual(held.status_code, 201, held.text)
        reservation_id = held.json()["data"]["id"]

        before_confirm = datetime.now(UTC)
        purchase = self.confirm(token_a, reservation_id, "purchase-a-1")
        self.assertEqual(purchase.status_code, 201, purchase.text)
        purchase_body = purchase.json()
        self.assertEqual(purchase_body["status"], "success")
        purchase_data = purchase_body["data"]
        self.assertEqual(purchase_data["id"], reservation_id)
        self.assertEqual(purchase_data["status"], "sold")
        self.assertIn("confirmed_at", purchase_data)
        self.assertNotIn("expires_at", purchase_data)
        self.assertEqual(
            purchase_data["event"],
            {
                "id": str(event_id),
                "name": "Integration Test Event",
                "starts_at": "2027-01-02T18:00:00Z",
            },
        )
        self.assertEqual(
            [(seat["tribune"], seat["row"], seat["number"]) for seat in purchase_data["seats"]],
            [("Tribuna Norte", "A", 1), ("Tribuna Norte", "B", 1)],
        )
        confirmed_at = datetime.fromisoformat(
            purchase_data["confirmed_at"].replace("Z", "+00:00")
        )
        self.assertGreaterEqual(confirmed_at, before_confirm - timedelta(seconds=1))
        self.assertNotIn("amount", purchase.text)
        self.assertNotIn("currency", purchase.text)

        replay = self.confirm(token_a, reservation_id, "purchase-a-1")
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(replay.json(), purchase_body)

        with self.session_factory() as session:
            sold_rows = list(
                session.scalars(
                    select(ReservationModel).where(
                        ReservationModel.reservation_request_id == reservation_id
                    )
                ).all()
            )
        self.assertEqual(len(sold_rows), 2)
        self.assertTrue(
            all(row.state is ReservationState.SOLD for row in sold_rows)
        )

        repeat_other_key = self.confirm(token_a, reservation_id, "purchase-a-2")
        self.assertEqual(repeat_other_key.status_code, 200, repeat_other_key.text)
        self.assertEqual(repeat_other_key.json()["data"]["id"], reservation_id)
        self.assertEqual(
            repeat_other_key.json()["data"]["confirmed_at"],
            purchase_data["confirmed_at"],
        )

        with self.session_factory() as session:
            confirmation_count = session.scalar(
                select(func.count())
                .select_from(ReservationRequestModel)
                .where(
                    ReservationRequestModel.target_request_id
                    == UUID(reservation_id)
                )
            )
        self.assertEqual(confirmation_count, 2)

        other_user_confirm = self.confirm(
            token_b, reservation_id, "purchase-b-steal"
        )
        self.assert_error(other_user_confirm, 404, "reservation_not_found")
        missing_confirm = self.confirm(token_a, uuid4(), "purchase-missing")
        self.assert_error(missing_confirm, 404, "reservation_not_found")

        second_reservation = self.reserve(
            token_a, event_id, [seats[2]], "hold-a-2"
        )
        self.assertEqual(second_reservation.status_code, 201)
        key_reuse_other_body = self.confirm(
            token_a, second_reservation.json()["data"]["id"], "purchase-a-1"
        )
        self.assert_error(key_reuse_other_body, 409, "idempotency_conflict")

        token_b_reservation = self.reserve(
            token_b, event_id, [seats[3]], "hold-b"
        )
        self.assertEqual(token_b_reservation.status_code, 201)
        token_b_purchase = self.confirm(
            token_b,
            token_b_reservation.json()["data"]["id"],
            "purchase-b-1",
        )
        self.assertEqual(token_b_purchase.status_code, 201, token_b_purchase.text)

        listing_a = self.list_purchases(token_a)
        self.assertEqual(listing_a.status_code, 200, listing_a.text)
        body_a = listing_a.json()
        self.assertEqual(body_a["status"], "success")
        self.assertEqual(len(body_a["data"]), 2)
        items_a = {item["id"]: item for item in body_a["data"]}
        sold_item = items_a[reservation_id]
        self.assertEqual(sold_item["status"], "sold")
        self.assertIn("confirmed_at", sold_item)
        self.assertNotIn("expires_at", sold_item)
        held_item = items_a[second_reservation.json()["data"]["id"]]
        self.assertEqual(held_item["status"], "held")
        self.assertEqual(
            held_item["expires_at"],
            second_reservation.json()["data"]["expires_at"],
        )
        self.assertNotIn("confirmed_at", held_item)
        self.assertNotIn("amount", listing_a.text)
        self.assertNotIn("currency", listing_a.text)

        listing_b = self.list_purchases(token_b)
        self.assertEqual(listing_b.status_code, 200)
        self.assertEqual(len(listing_b.json()["data"]), 1)
        self.assertEqual(
            listing_b.json()["data"][0]["id"],
            token_b_reservation.json()["data"]["id"],
        )
        self.assertEqual(listing_b.json()["data"][0]["status"], "sold")

        unauthenticated = self.client.get("/v1/purchases")
        self.assert_error(unauthenticated, 401, "authentication_required")

    def test_confirm_and_expiration_race_never_sells_expired_seat(self) -> None:
        catalog = self.create_catalog(seat_count=1)
        token, _ = self.signup("race-expiry")
        event_id = catalog["event_id"]
        seat_id = catalog["seat_ids"][0]
        held = self.reserve(token, event_id, [seat_id], "race-expiry-hold")
        self.assertEqual(held.status_code, 201, held.text)
        reservation_id = UUID(held.json()["data"]["id"])

        with self.session_factory() as session, session.begin():
            session.execute(
                sql_update(ReservationModel)
                .where(
                    ReservationModel.reservation_request_id == reservation_id
                )
                .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )

        barrier = Barrier(2)

        def confirm_worker():
            with TestClient(self.app) as client:
                barrier.wait(timeout=10)
                return self.confirm(
                    token, reservation_id, "race-expiry-confirm", client
                )

        def expire_worker():
            with self.session_factory() as session, session.begin():
                barrier.wait(timeout=10)
                session.execute(
                    sql_update(ReservationModel)
                    .where(
                        ReservationModel.reservation_request_id == reservation_id,
                        ReservationModel.state == ReservationState.HELD,
                        ReservationModel.expires_at.is_not(None),
                        ReservationModel.expires_at <= datetime.now(UTC),
                    )
                    .values(
                        state=ReservationState.RELEASED,
                        updated_at=datetime.now(UTC),
                    )
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            confirm_future = executor.submit(confirm_worker)
            expire_future = executor.submit(expire_worker)
            confirm_response = confirm_future.result(timeout=20)
            expire_future.result(timeout=20)

        self.assertEqual(confirm_response.status_code, 409, confirm_response.text)
        self.assertEqual(confirm_response.json()["status"], "error")
        self.assertIn(
            confirm_response.json()["data"]["code"],
            ("reservation_expired", "reservation_not_active"),
        )
        with self.session_factory() as session:
            state = session.scalar(
                select(ReservationModel.state).where(
                    ReservationModel.reservation_request_id == reservation_id
                )
            )
        self.assertEqual(state, ReservationState.RELEASED)

        valid_held = self.reserve(token, event_id, [seat_id], "valid-after-race")
        self.assertEqual(valid_held.status_code, 201, valid_held.text)
        valid_id = UUID(valid_held.json()["data"]["id"])
        barrier_valid = Barrier(2)

        def confirm_valid_worker():
            with TestClient(self.app) as client:
                barrier_valid.wait(timeout=10)
                return self.confirm(token, valid_id, "valid-confirm", client)

        def expire_valid_worker():
            with self.session_factory() as session, session.begin():
                barrier_valid.wait(timeout=10)
                session.execute(
                    sql_update(ReservationModel)
                    .where(
                        ReservationModel.reservation_request_id == valid_id,
                        ReservationModel.state == ReservationState.HELD,
                        ReservationModel.expires_at.is_not(None),
                        ReservationModel.expires_at <= datetime.now(UTC),
                    )
                    .values(
                        state=ReservationState.RELEASED,
                        updated_at=datetime.now(UTC),
                    )
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            confirm_future = executor.submit(confirm_valid_worker)
            expire_future = executor.submit(expire_valid_worker)
            confirm_response = confirm_future.result(timeout=20)
            expire_future.result(timeout=20)
        self.assertEqual(confirm_response.status_code, 201, confirm_response.text)
        with self.session_factory() as session:
            state = session.scalar(
                select(ReservationModel.state).where(
                    ReservationModel.reservation_request_id == valid_id
                )
            )
        self.assertEqual(state, ReservationState.SOLD)

    def test_configurable_ttl_and_max_seats(self) -> None:
        catalog = self.create_catalog(seat_count=3)
        token, _ = self.signup("config")
        event_id = catalog["event_id"]
        seats = catalog["seat_ids"]
        custom_app = create_app(
            auth_settings=self.auth_settings,
            database_url=self.database_url,
            reservation_settings=ReservationSettings(
                ttl_seconds=120,
                max_seats_per_reservation=2,
            ),
        )
        try:
            with TestClient(custom_app) as client:
                before = datetime.now(UTC)
                response = self.reserve(
                    token, event_id, seats[:2], "custom-config", client
                )
                self.assertEqual(response.status_code, 201, response.text)
                expires_at = datetime.fromisoformat(
                    response.json()["data"]["expires_at"].replace("Z", "+00:00")
                )
                self.assertGreaterEqual(
                    (expires_at - before).total_seconds(), 119
                )
                self.assertLessEqual(
                    (expires_at - before).total_seconds(), 125
                )

                too_many = self.reserve(
                    token, event_id, seats, "custom-config-too-many", client
                )
                self.assert_error(
                    too_many, 422, "invalid_reservation_request"
                )
        finally:
            custom_app.state.engine.dispose()


if __name__ == "__main__":
    unittest.main()
