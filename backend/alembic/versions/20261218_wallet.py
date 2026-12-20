"""Location discovery and courier wallet ledger.

Revision ID: 20261218_wallet
Revises: 42e4c2ac794f
"""
from alembic import op
import sqlalchemy as sa

revision = "20261218_wallet"
down_revision = "42e4c2ac794f"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("shops", sa.Column("city", sa.String(80), nullable=False, server_default="Bengaluru"))
    op.add_column("shops", sa.Column("category", sa.String(64), nullable=False, server_default="grocery"))
    op.add_column("shops", sa.Column("lat", sa.Float(), nullable=True))
    op.add_column("shops", sa.Column("lng", sa.Float(), nullable=True))
    op.add_column("shops", sa.Column("specialties", sa.String(300), nullable=True))
    op.create_table("wallet_entries",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("courier_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("order_id", sa.BigInteger(), sa.ForeignKey("orders.id"), nullable=True),
        sa.Column("purchase_id", sa.BigInteger(), sa.ForeignKey("shop_purchases.id"), nullable=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("source_key", sa.String(128), nullable=False, unique=True),
        sa.Column("reason", sa.String(300), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("settled_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_wallet_entries_courier_id", "wallet_entries", ["courier_id"])
    # Preserve historical delivery credits and settlement status.
    op.execute("""INSERT INTO wallet_entries (courier_id, order_id, kind, amount_paise, status, source_key, reason, created_at, settled_at)
        SELECT o.courier_id, o.id, 'DELIVERY_EARNING', s.courier_payout_paise, s.status,
               'delivery:' || o.id, 'Historical delivery earning', COALESCE(o.delivered_at, s.created_at), s.settled_at
        FROM orders o JOIN settlements s ON s.order_id = o.id
        WHERE o.courier_id IS NOT NULL AND o.delivered_at IS NOT NULL AND s.courier_payout_paise > 0""")


def downgrade():
    op.drop_index("ix_wallet_entries_courier_id", table_name="wallet_entries")
    op.drop_table("wallet_entries")
    for name in ("specialties", "lng", "lat", "category", "city"):
        op.drop_column("shops", name)
