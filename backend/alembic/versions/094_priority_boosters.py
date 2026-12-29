"""发单人优先名单和剩余名额的公开时间。"""

from alembic import op
import sqlalchemy as sa

revision = "094_priority_boosters"
down_revision = "093_recharge_checkout"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "publisher_priorities",
        sa.Column("publisher_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("booster_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_priority_booster_publisher", "publisher_priorities", ["booster_id", "publisher_id"])
    op.add_column("orders", sa.Column("priority_until", sa.DateTime(), nullable=True))
    op.add_column("orders", sa.Column("priority_release_pending", sa.Boolean(), nullable=False, server_default="0"))
    op.create_index("ix_orders_priority_release", "orders", ["priority_release_pending", "priority_until"])


def downgrade() -> None:
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM publisher_priorities LIMIT 1")) or db.scalar(
        sa.text("SELECT 1 FROM orders WHERE priority_until IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError("已有优先名单或优先单，请保留表结构并使用支持优先期的后端")
    op.drop_index("ix_orders_priority_release", table_name="orders")
    op.drop_column("orders", "priority_release_pending")
    op.drop_column("orders", "priority_until")
    op.drop_table("publisher_priorities")
