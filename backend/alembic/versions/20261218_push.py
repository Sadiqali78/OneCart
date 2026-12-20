"""Registered mobile push devices.

Revision ID: 20261218_push
Revises: 20261218_wallet
"""
from alembic import op
import sqlalchemy as sa

revision = "20261218_push"
down_revision = "20261218_wallet"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("push_devices",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token", sa.String(512), nullable=False, unique=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_push_devices_user_id", "push_devices", ["user_id"])


def downgrade():
    op.drop_index("ix_push_devices_user_id", table_name="push_devices")
    op.drop_table("push_devices")
