"""Scope idempotency keys by user and operation.

Revision ID: 0003_scope_idempotency_key
Revises: 0002_add_reservation_model
Create Date: 2026-12-22
"""

from alembic import op

revision = "0003_scope_idempotency_key"
down_revision = "0002_add_reservation_model"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_reservation_requests_idempotency_key",
        "reservation_requests",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_reservation_requests_user_operation_key",
        "reservation_requests",
        ["user_id", "operation", "idempotency_key"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_reservation_requests_user_operation_key",
        "reservation_requests",
        type_="unique",
    )
    op.create_unique_constraint(
        "uq_reservation_requests_idempotency_key",
        "reservation_requests",
        ["idempotency_key"],
    )
