"""Add reservation model tables and enum types.

Revision ID: 0002_add_reservation_model
Revises: 0001_create_users
Create Date: 2026-12-22
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002_add_reservation_model"
down_revision = "0001_create_users"
branch_labels = None
depends_on = None

reservation_state_enum = postgresql.ENUM(
    "held",
    "sold",
    "released",
    name="reservation_state",
    create_type=False,
)
request_operation_enum = postgresql.ENUM(
    "create_reservation",
    "confirm_reservation",
    name="request_operation",
    create_type=False,
)
reservation_request_outcome_enum = postgresql.ENUM(
    "succeeded",
    name="reservation_request_outcome",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    reservation_state_enum.create(bind, checkfirst=False)
    request_operation_enum.create(bind, checkfirst=False)
    reservation_request_outcome_enum.create(bind, checkfirst=False)

    op.create_table(
        "stadiums",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "tribunes",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("stadium_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.ForeignKeyConstraint(["stadium_id"], ["stadiums.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "seats",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tribune_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("stadium_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("row_label", sa.String(length=16), nullable=False),
        sa.Column("seat_number", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["stadium_id"], ["stadiums.id"]),
        sa.ForeignKeyConstraint(["tribune_id"], ["tribunes.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tribune_id", "row_label", "seat_number", name="uq_seats_location"
        ),
    )
    op.create_table(
        "events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("stadium_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["stadium_id"], ["stadiums.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "reservation_requests",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("operation", request_operation_enum, nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("outcome", reservation_request_outcome_enum, nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column(
            "response_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("event_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("target_request_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(operation = 'create_reservation' AND event_id IS NOT NULL "
            "AND target_request_id IS NULL) OR "
            "(operation = 'confirm_reservation' AND event_id IS NULL "
            "AND target_request_id IS NOT NULL)",
            name="ck_reservation_requests_operation_target",
        ),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"]),
        sa.ForeignKeyConstraint(["target_request_id"], ["reservation_requests.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "id", "event_id", name="uq_reservation_requests_id_event"
        ),
        sa.UniqueConstraint(
            "idempotency_key", name="uq_reservation_requests_idempotency_key"
        ),
    )
    op.create_table(
        "reservations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("reservation_request_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("seat_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("state", reservation_state_enum, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"]),
        sa.ForeignKeyConstraint(["seat_id"], ["seats.id"]),
        sa.ForeignKeyConstraint(
            ["reservation_request_id", "event_id"],
            ["reservation_requests.id", "reservation_requests.event_id"],
            name="fk_reservations_request_event",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_reservations_active_event_seat",
        "reservations",
        ["event_id", "seat_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('held', 'sold')"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_reservations_active_event_seat", table_name="reservations"
    )
    op.drop_table("reservations")
    op.drop_table("reservation_requests")
    op.drop_table("events")
    op.drop_table("seats")
    op.drop_table("tribunes")
    op.drop_table("stadiums")

    bind = op.get_bind()
    reservation_request_outcome_enum.drop(bind, checkfirst=False)
    request_operation_enum.drop(bind, checkfirst=False)
    reservation_state_enum.drop(bind, checkfirst=False)
