import unittest

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects import postgresql

from app.infrastructure.persistence.models import Base


class ReservationModelTests(unittest.TestCase):
    def test_reservation_tables_are_registered_with_base_metadata(self) -> None:
        expected_tables = {
            "stadiums",
            "tribunes",
            "seats",
            "events",
            "reservation_requests",
            "reservations",
        }

        self.assertTrue(expected_tables.issubset(Base.metadata.tables))

    def test_seat_has_physical_location_uniqueness_and_individual_foreign_keys(
        self,
    ) -> None:
        seats = Base.metadata.tables["seats"]
        expected_location = ("tribune_id", "row_label", "seat_number")
        unique_location = any(
            isinstance(constraint, UniqueConstraint)
            and tuple(column.name for column in constraint.columns)
            == expected_location
            for constraint in seats.constraints
        ) or any(
            isinstance(index, Index)
            and index.unique
            and tuple(column.name for column in index.columns) == expected_location
            for index in seats.indexes
        )
        self.assertTrue(unique_location)
        self.assertEqual(
            {foreign_key.target_fullname for foreign_key in seats.foreign_keys},
            {"tribunes.id", "stadiums.id"},
        )

    def test_request_key_is_unique_and_operation_fields_are_consistent(self) -> None:
        requests = Base.metadata.tables["reservation_requests"]
        expected_key = ("user_id", "operation", "idempotency_key")
        unique_request_key = any(
            isinstance(constraint, UniqueConstraint)
            and tuple(column.name for column in constraint.columns) == expected_key
            for constraint in requests.constraints
        ) or any(
            isinstance(index, Index)
            and index.unique
            and tuple(column.name for column in index.columns) == expected_key
            for index in requests.indexes
        )
        self.assertTrue(unique_request_key)

        checks = [
            constraint
            for constraint in requests.constraints
            if isinstance(constraint, CheckConstraint)
        ]
        operation_check = next(
            constraint
            for constraint in checks
            if "event_id" in str(constraint.sqltext)
            and "target_request_id" in str(constraint.sqltext)
        )
        check_sql = str(operation_check.sqltext)
        self.assertIn("create_reservation", check_sql)
        self.assertIn("confirm_reservation", check_sql)

    def test_active_reservations_have_partial_unique_event_seat_index(self) -> None:
        reservations = Base.metadata.tables["reservations"]
        active_index = next(
            index
            for index in reservations.indexes
            if isinstance(index, Index)
            and index.name == "uq_reservations_active_event_seat"
        )

        self.assertTrue(active_index.unique)
        self.assertEqual(
            tuple(column.name for column in active_index.columns),
            ("event_id", "seat_id"),
        )
        predicate = str(
            active_index.dialect_options["postgresql"]["where"].compile(
                dialect=postgresql.dialect()
            )
        )
        self.assertIn("held", predicate)
        self.assertIn("sold", predicate)

    def test_held_reservations_have_partial_expiration_index(self) -> None:
        reservations = Base.metadata.tables["reservations"]
        expiration_index = next(
            index
            for index in reservations.indexes
            if isinstance(index, Index)
            and index.name == "ix_reservations_expiration_held"
        )

        self.assertFalse(expiration_index.unique)
        self.assertEqual(
            tuple(column.name for column in expiration_index.columns),
            ("expires_at", "id"),
        )
        predicate = str(
            expiration_index.dialect_options["postgresql"]["where"].compile(
                dialect=postgresql.dialect()
            )
        )
        self.assertIn("held", predicate)
        self.assertIn("expires_at IS NOT NULL", predicate)

    def test_reservation_request_foreign_key_matches_event(self) -> None:
        reservations = Base.metadata.tables["reservations"]
        request_event_foreign_key = next(
            constraint
            for constraint in reservations.constraints
            if isinstance(constraint, ForeignKeyConstraint)
            and tuple(column.name for column in constraint.columns)
            == ("reservation_request_id", "event_id")
        )

        self.assertEqual(
            tuple(element.target_fullname for element in request_event_foreign_key.elements),
            ("reservation_requests.id", "reservation_requests.event_id"),
        )


if __name__ == "__main__":
    unittest.main()
