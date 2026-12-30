"""记录码支付浮动后的实际应付金额，旧单默认沿用原充值金额。"""
from alembic import op
import sqlalchemy as sa

revision = "098_payable_recharge"
down_revision = "097_channel_checkout"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "recharge_orders",
        sa.Column("payable_amount", sa.Numeric(12, 2), nullable=True),
    )
    # 只回填曾实际生成过付款码的尝试（READY/PAID）里不低于面额的浮动报价；
    # 旧版取码即被拦的 FAILED 尝试从未下发二维码，不能当作已确认应付金额。
    op.execute(sa.text(
        "UPDATE recharge_orders o SET o.payable_amount = ("
        "SELECT a.qr_quoted_amount FROM recharge_attempts a "
        "WHERE a.order_id=o.id AND a.qr_quoted_amount IS NOT NULL "
        "AND a.qr_state IN ('READY','PAID') AND a.qr_quoted_amount >= o.amount "
        "ORDER BY a.sequence DESC LIMIT 1) "
        "WHERE o.payable_amount IS NULL"
    ))


def downgrade() -> None:
    if op.get_bind().scalar(sa.text(
        "SELECT 1 FROM recharge_orders WHERE payable_amount IS NOT NULL "
        "AND payable_amount <> amount LIMIT 1"
    )):
        raise RuntimeError("已有浮动金额充值订单，请保留 098 表结构和支持浮动入账的后端")
    op.drop_column("recharge_orders", "payable_amount")
