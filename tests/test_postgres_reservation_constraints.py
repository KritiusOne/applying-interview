import unittest
from datetime import datetime, timezone
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.application.ports.reservation_ports import (
    ReservationRequestOperation,
    ReservationRequestOutcome,
)
from app.domain.entities.reservation import ReservationState
from app.infrastructure.config.config import settings
from app.infrastructure.config.database import parse_database_url
from app.infrastructure.persistence.models import (
    EventModel,
    ReservationModel,
    ReservationRequestModel,
    SeatModel,
    StadiumModel,
    TribuneModel,
    UserModel,
)
from app.infrastructure.persistence.database import (
    create_database_engine,
    create_session_factory,
)

_TEST_DATABASE_URL = settings.postgres_test_database_url


@unittest.skipUnless(
    _TEST_DATABASE_URL,
    "Set POSTGRES_TEST_DATABASE_URL to an isolated database ending in _test.",
)
class PostgreSQLReservationConstraintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        assert _TEST_DATABASE_URL is not None
        cls.database_url = parse_database_url(_TEST_DATABASE_URL.get_secret_value())
        if not cls.database_url.database or not cls.database_url.database.endswith(
            "_test"
        ):
            raise RuntimeError(
                "POSTGRES_TEST_DATABASE_URL must target a database ending in _test."
            )

        alembic_config = Config("alembic.ini")
        alembic_config.attributes["database_url"] = cls.database_url
        command.upgrade(alembic_config, "head")

        cls.engine = create_database_engine(cls.database_url)
        cls.session_factory = create_session_factory(cls.engine)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.engine.dispose()

    def test_partial_unique_index_allows_released_history_but_rejects_second_active(
        self,
    ) -> None:
        now = datetime.now(timezone.utc)
        user_id = uuid4()
        stadium_id = uuid4()
        tribune_id = uuid4()
        seat_id = uuid4()
        event_id = uuid4()
        released_request_id = uuid4()
        active_request_id = uuid4()
        duplicate_request_id = uuid4()

        try:
            with self.session_factory() as session:
                session.add(
                    UserModel(
                        id=user_id,
                        email=f"reservation-test-{uuid4().hex}@example.com",
                        password_hash="test-hash",
                        created_at=now,
                    )
                )
                session.flush()
                session.add(StadiumModel(id=stadium_id, name="Test Stadium"))
                session.flush()
                session.add(
                    TribuneModel(
                        id=tribune_id,
                        stadium_id=stadium_id,
                        name="Test Tribune",
                    )
                )
                session.flush()
                session.add(
                    SeatModel(
                        id=seat_id,
                        tribune_id=tribune_id,
                        stadium_id=stadium_id,
                        row_label="A",
                        seat_number=1,
                    )
                )
                session.add(
                    EventModel(
                        id=event_id,
                        stadium_id=stadium_id,
                        name="Test Event",
                        starts_at=now,
                    )
                )
                session.flush()

                for request_id in (released_request_id, active_request_id):
                    session.add(
                        ReservationRequestModel(
                            id=request_id,
                            user_id=user_id,
                            operation=ReservationRequestOperation.CREATE_RESERVATION,
                            idempotency_key=f"reservation-test-{uuid4().hex}",
                            request_hash="test-hash",
                            outcome=ReservationRequestOutcome.SUCCEEDED,
                            response_status=201,
                            response_payload={},
                            event_id=event_id,
                            created_at=now,
                        )
                    )
                session.flush()
                session.add_all(
                    [
                        ReservationModel(
                            id=uuid4(),
                            reservation_request_id=released_request_id,
                            event_id=event_id,
                            seat_id=seat_id,
                            state=ReservationState.RELEASED,
                            expires_at=None,
                            created_at=now,
                            updated_at=now,
                        ),
                        ReservationModel(
                            id=uuid4(),
                            reservation_request_id=active_request_id,
                            event_id=event_id,
                            seat_id=seat_id,
                            state=ReservationState.HELD,
                            expires_at=None,
                            created_at=now,
                            updated_at=now,
                        ),
                    ]
                )
                session.commit()

            with self.session_factory() as session:
                with self.assertRaises(IntegrityError):
                    with session.begin():
                        session.add(
                            ReservationRequestModel(
                                id=duplicate_request_id,
                                user_id=user_id,
                                operation=ReservationRequestOperation.CREATE_RESERVATION,
                                idempotency_key=f"reservation-test-{uuid4().hex}",
                                request_hash="duplicate-hash",
                                outcome=ReservationRequestOutcome.SUCCEEDED,
                                response_status=201,
                                response_payload={},
                                event_id=event_id,
                                created_at=now,
                            )
                        )
                        session.flush()
                        session.add(
                            ReservationModel(
                                id=uuid4(),
                                reservation_request_id=duplicate_request_id,
                                event_id=event_id,
                                seat_id=seat_id,
                                state=ReservationState.SOLD,
                                expires_at=None,
                                created_at=now,
                                updated_at=now,
                            )
                        )
                        session.flush()
        finally:
            with Session(self.engine) as session, session.begin():
                session.execute(
                    delete(ReservationModel).where(
                        ReservationModel.event_id == event_id
                    )
                )
                session.execute(
                    delete(ReservationRequestModel).where(
                        ReservationRequestModel.id.in_(
                            (released_request_id, active_request_id)
                        )
                    )
                )
                session.execute(delete(EventModel).where(EventModel.id == event_id))
                session.execute(delete(SeatModel).where(SeatModel.id == seat_id))
                session.execute(
                    delete(TribuneModel).where(TribuneModel.id == tribune_id)
                )
                session.execute(
                    delete(StadiumModel).where(StadiumModel.id == stadium_id)
                )
                session.execute(delete(UserModel).where(UserModel.id == user_id))


if __name__ == "__main__":
    unittest.main()
