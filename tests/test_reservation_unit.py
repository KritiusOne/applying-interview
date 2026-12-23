import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.application.reservation_support import (
    confirm_reservation_fingerprint,
    create_reservation_fingerprint,
    purchase_response_data,
)
from app.domain.entities.purchase import Purchase, PurchaseEvent, PurchaseSeat
from app.domain.entities.reservation import Reservation, ReservationState
from app.infrastructure.config.config import Settings
from app.infrastructure.config.reservation import ReservationSettings
from app.main import create_app
from app.presentation.schemas.reservation import PurchaseResponse


class ReservationSettingsTests(unittest.TestCase):
    def test_reservation_env_defaults_are_optional(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings(_env_file=None)

        self.assertEqual(settings.reservation_ttl_seconds, 600)
        self.assertEqual(settings.max_seats_per_reservation, 6)

    def test_reservation_env_values_can_be_overridden_within_limits(self) -> None:
        with patch.dict(
            os.environ,
            {
                "RESERVATION_TTL_SECONDS": "120",
                "MAX_SEATS_PER_RESERVATION": "2",
            },
            clear=True,
        ):
            settings = Settings(_env_file=None)

        self.assertEqual(settings.reservation_ttl_seconds, 120)
        self.assertEqual(settings.max_seats_per_reservation, 2)

    def test_reservation_env_rejects_limits_above_allowed_values(self) -> None:
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, max_seats_per_reservation=7)
        with self.assertRaises(ValidationError):
            Settings(_env_file=None, reservation_ttl_seconds=0)
        with self.assertRaises(ValueError):
            ReservationSettings(ttl_seconds=0)
        with self.assertRaises(ValueError):
            ReservationSettings(max_seats_per_reservation=7)


class ReservationDomainTests(unittest.TestCase):
    def test_held_reservation_expiry_and_confirmation_window(self) -> None:
        now = datetime.now(UTC)
        base = {
            "id": uuid4(),
            "reservation_request_id": uuid4(),
            "event_id": uuid4(),
            "seat_id": uuid4(),
            "state": ReservationState.HELD,
            "created_at": now,
            "updated_at": now,
        }
        valid = Reservation(**base, expires_at=now + timedelta(minutes=1))
        expired = Reservation(**base, expires_at=now - timedelta(seconds=1))
        missing_expiry = Reservation(**base, expires_at=None)
        sold = Reservation(
            **{**base, "state": ReservationState.SOLD},
            expires_at=now + timedelta(minutes=1),
        )

        self.assertFalse(valid.is_expired(now))
        self.assertTrue(valid.can_be_confirmed(now))
        self.assertTrue(expired.is_expired(now))
        self.assertFalse(expired.can_be_confirmed(now))
        self.assertFalse(missing_expiry.is_expired(now))
        self.assertFalse(missing_expiry.can_be_confirmed(now))
        self.assertFalse(sold.is_expired(now))
        self.assertFalse(sold.can_be_confirmed(now))


class PurchaseResponseSerializationTests(unittest.TestCase):
    def test_status_and_timestamps_distinguish_held_sold_and_released(self) -> None:
        now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
        purchase_id = uuid4()
        event = PurchaseEvent(
            id=uuid4(),
            name="Event",
            starts_at=now + timedelta(days=1),
        )
        seats = (
            PurchaseSeat(
                id=uuid4(),
                tribune="Tribuna Norte",
                row="A",
                number=1,
            ),
        )
        cases = [
            (
                Purchase(
                    id=purchase_id,
                    event=event,
                    seats=seats,
                    status=ReservationState.HELD,
                    created_at=now,
                    expires_at=now + timedelta(minutes=10),
                ),
                "held",
                "expires_at",
                "confirmed_at",
            ),
            (
                Purchase(
                    id=purchase_id,
                    event=event,
                    seats=seats,
                    status=ReservationState.SOLD,
                    created_at=now,
                    confirmed_at=now + timedelta(minutes=1),
                ),
                "sold",
                "confirmed_at",
                "expires_at",
            ),
            (
                Purchase(
                    id=purchase_id,
                    event=event,
                    seats=seats,
                    status=ReservationState.RELEASED,
                    created_at=now,
                    expires_at=now + timedelta(minutes=10),
                ),
                "released",
                "expires_at",
                "confirmed_at",
            ),
        ]

        for purchase, expected_status, present_field, absent_field in cases:
            with self.subTest(status=expected_status):
                data = purchase_response_data(purchase)
                self.assertEqual(data["status"], expected_status)
                self.assertIn(present_field, data)
                self.assertNotIn(absent_field, data)
                parsed = PurchaseResponse.model_validate(data)
                self.assertEqual(parsed.status, expected_status)


class ReservationFingerprintTests(unittest.TestCase):
    def test_fingerprints_are_stable_sha256_values(self) -> None:
        event_id = uuid4()
        seat_ids = tuple(sorted((uuid4(), uuid4())))
        first = create_reservation_fingerprint(event_id, seat_ids)
        second = create_reservation_fingerprint(event_id, seat_ids)
        changed_event = create_reservation_fingerprint(uuid4(), seat_ids)
        changed_seats = create_reservation_fingerprint(event_id, seat_ids[:1])

        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertNotEqual(first, changed_event)
        self.assertNotEqual(first, changed_seats)
        self.assertNotEqual(
            first, confirm_reservation_fingerprint(uuid4())
        )


class OpenApiTests(unittest.TestCase):
    def test_openapi_includes_reservation_and_purchase_contracts(self) -> None:
        client = TestClient(create_app())
        response = client.get("/openapi.json")
        self.assertEqual(response.status_code, 200, response.text)
        paths = response.json()["paths"]
        self.assertIn("/v1/reservations", paths)
        self.assertIn("/v1/purchases", paths)
        self.assertIn("post", paths["/v1/reservations"])
        self.assertIn("post", paths["/v1/purchases"])
        self.assertIn("get", paths["/v1/purchases"])
        schemas = response.json()["components"]["schemas"]
        self.assertIn("ReservationCreateRequest", schemas)
        self.assertIn("PurchaseResponse", schemas)
        self.assertIn("ErrorEnvelope", schemas)
        purchase_status = schemas["PurchaseResponse"]["properties"]["status"]
        self.assertEqual(
            set(purchase_status["enum"]), {"held", "sold", "released"}
        )

    def test_docs_and_openapi_can_be_disabled(self) -> None:
        client = TestClient(create_app(docs_enabled=False))
        self.assertEqual(client.get("/health").status_code, 200)
        self.assertEqual(client.get("/docs").status_code, 404)
        self.assertEqual(client.get("/redoc").status_code, 404)
        self.assertEqual(client.get("/openapi.json").status_code, 404)

    def test_unconfigured_reservation_persistence_fails_closed(self) -> None:
        client = TestClient(create_app())
        response = client.post(
            "/v1/reservations",
            json={
                "event_id": str(uuid4()),
                "seat_ids": [str(uuid4())],
            },
            headers={
                "Authorization": "Bearer not-a-real-token",
                "Idempotency-Key": "unconfigured",
            },
        )
        self.assertEqual(response.status_code, 503, response.text)
        payload = response.json()
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["data"]["code"], "service_unavailable")


if __name__ == "__main__":
    unittest.main()
