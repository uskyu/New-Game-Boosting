"""本站充值单保留唯一余额流水；每次打开收银台另记一次支付尝试。"""

import sqlalchemy as sa
from alembic import op

revision = "093_recharge_checkout"
down_revision = "092_after_sale_proof"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_settings", sa.Column("checkout_minutes", sa.Integer(), nullable=False, server_default="30"))
    op.add_column("recharge_orders", sa.Column("expires_at", sa.DateTime()))
    op.create_table(
        "recharge_attempts",
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("recharge_orders.id", ondelete="CASCADE"), primary_key=True, autoincrement=False),
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("trade_no", sa.String(64), unique=True, nullable=False),
        sa.Column("gateway_fingerprint", sa.String(64), nullable=False),
        sa.Column("attempt_id", sa.String(32), nullable=False),
        sa.Column("provider_no", sa.String(64)),
        sa.Column("paid_at", sa.DateTime()),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("device", sa.String(32), nullable=False),
        sa.Column("attempted_at", sa.DateTime(), nullable=False),
        sa.Column("submitted_at", sa.DateTime()),
        sa.Column("left_at", sa.DateTime()),
        sa.Column("returned_at", sa.DateTime()),
        sa.Column("last_error", sa.String(12)),
        sa.Column("error_at", sa.DateTime()),
        sa.Column("query_result", sa.String(24)),
        sa.Column("checked_at", sa.DateTime()),
    )


def downgrade() -> None:
    # 删除映射将使尚在路上的重试回调找不到本站订单，正常回退必须保留该表。
    if op.get_bind().scalar(sa.text("SELECT 1 FROM recharge_attempts LIMIT 1")):
        raise RuntimeError("已有收银台记录，请保留 093 表结构与支持多次支付回调的后端")
    op.drop_table("recharge_attempts")
    op.drop_column("recharge_orders", "expires_at")
    op.drop_column("payment_settings", "checkout_minutes")
