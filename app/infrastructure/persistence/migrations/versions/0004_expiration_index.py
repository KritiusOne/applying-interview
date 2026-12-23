"""Add partial index for held reservation expiration scans.

Revision ID: 0004_expiration_index
Revises: 0003_scope_idempotency_key
Create Date: 2026-12-23
"""

from alembic import op
import sqlalchemy as sa

revision = "0004_expiration_index"
down_revision = "0003_scope_idempotency_key"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_reservations_expiration_held",
        "reservations",
        ["expires_at", "id"],
        unique=False,
        postgresql_where=sa.text(
            "state = 'held' AND expires_at IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_reservations_expiration_held", table_name="reservations"
    )
