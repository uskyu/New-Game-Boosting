"""按支付渠道选择收银台，保留二维码核对失败的脱敏原因。"""
from alembic import op
import sqlalchemy as sa

revision = "097_channel_checkout"
down_revision = "096_alipay_checkout"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_gateways", sa.Column(
        "wxpay_mode", sa.String(12), nullable=False, server_default="REDIRECT",
    ))
    op.add_column("recharge_attempts", sa.Column("qr_mismatch", sa.String(24), nullable=True))
    op.add_column("recharge_attempts", sa.Column("qr_quoted_amount", sa.Numeric(12, 2), nullable=True))
    # 历史付款没有 receipt_key，按原始平台流水核对，不重写旧账。
    op.create_index("ix_recharge_epay_trade", "recharge_orders", ["epay_trade_no"])
    op.create_index("ix_attempt_provider_no", "recharge_attempts", ["provider_no"])


def downgrade() -> None:
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM payment_gateways WHERE wxpay_mode <> 'REDIRECT' LIMIT 1")) or db.scalar(
        sa.text("SELECT 1 FROM recharge_attempts a JOIN recharge_orders o ON o.id=a.order_id "
                "WHERE (o.payment_method='wxpay' AND a.qr_state IS NOT NULL) "
                "OR a.qr_mismatch IS NOT NULL OR a.qr_quoted_amount IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError("已有微信站内支付或支付核对记录，请保留 097 表结构和支持双渠道的后端")
    op.drop_index("ix_attempt_provider_no", table_name="recharge_attempts")
    op.drop_index("ix_recharge_epay_trade", table_name="recharge_orders")
    op.drop_column("recharge_attempts", "qr_quoted_amount")
    op.drop_column("recharge_attempts", "qr_mismatch")
    op.drop_column("payment_gateways", "wxpay_mode")
