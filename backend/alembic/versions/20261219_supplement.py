"""Allow one original payment and one customer-approved charge per purchase.

Revision ID: 20261219_supplement
Revises: 20261218_push
"""
from alembic import op
import sqlalchemy as sa

revision = "20261219_supplement"
down_revision = "20261218_push"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("payments", sa.Column("purchase_id", sa.BigInteger(), nullable=True))
    op.add_column("payments", sa.Column("customer_approved_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key("fk_payments_purchase", "payments", "shop_purchases", ["purchase_id"], ["id"], ondelete="CASCADE")
    op.create_unique_constraint("uq_payments_purchase", "payments", ["purchase_id"])
    op.drop_constraint("payments_order_id_key", "payments", type_="unique")
    op.create_index("ix_payments_order_id", "payments", ["order_id"])
    op.create_index("uq_payments_original_order", "payments", ["order_id"], unique=True, postgresql_where=sa.text("purchase_id IS NULL"))


def downgrade():
    # A downgrade cannot represent the extra payments; require a backup/data migration if any exist.
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT EXISTS (SELECT 1 FROM payments WHERE purchase_id IS NOT NULL)")).scalar():
        raise RuntimeError("Supplemental payments exist; downgrade would lose payment history")
    op.drop_index("uq_payments_original_order", table_name="payments")
    op.drop_index("ix_payments_order_id", table_name="payments")
    op.create_unique_constraint("payments_order_id_key", "payments", ["order_id"])
    op.drop_constraint("uq_payments_purchase", "payments", type_="unique")
    op.drop_constraint("fk_payments_purchase", "payments", type_="foreignkey")
    op.drop_column("payments", "customer_approved_at")
    op.drop_column("payments", "purchase_id")
