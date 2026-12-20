"""Verified customer identities and payment after collection.

Revision ID: 20261219_customer_flow
Revises: 20261219_supplement
"""
from alembic import op
import sqlalchemy as sa

revision = "20261219_customer_flow"
down_revision = "20261219_supplement"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("auth_rate_limits", sa.Column("key", sa.String(64), primary_key=True),
                    sa.Column("attempts", sa.Integer(), nullable=False),
                    sa.Column("window_started", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_auth_rate_limits_window_started", "auth_rate_limits", ["window_started"])
    op.add_column("users", sa.Column("firebase_uid", sa.String(128), nullable=True))
    op.create_unique_constraint("uq_users_firebase_uid", "users", ["firebase_uid"])
    op.add_column("orders", sa.Column("pricing_mode", sa.String(24), nullable=False, server_default="PREPAID"))
    op.add_column("orders", sa.Column("estimated_total", sa.Numeric(10, 2), nullable=True))
    op.add_column("orders", sa.Column("price_finalized_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("pickups", sa.Column("arrived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    if op.get_bind().execute(sa.text("SELECT EXISTS (SELECT 1 FROM orders WHERE pricing_mode = 'AFTER_COLLECTION')")).scalar():
        raise RuntimeError("Orders with payment after collection exist; preserve their pricing history")
    op.drop_column("pickups", "arrived_at")
    op.drop_column("orders", "price_finalized_at")
    op.drop_column("orders", "estimated_total")
    op.drop_column("orders", "pricing_mode")
    op.drop_constraint("uq_users_firebase_uid", "users", type_="unique")
    op.drop_column("users", "firebase_uid")
    op.drop_table("auth_rate_limits")
