"""按网关选择支付宝收银台，已有网关及尝试保持跳转模式。"""

from alembic import op
import sqlalchemy as sa

revision = "096_alipay_checkout"
down_revision = "095_withdrawal_ban"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment_gateways", sa.Column(
        "alipay_mode", sa.String(12), nullable=False, server_default="REDIRECT",
    ))
    op.add_column("recharge_attempts", sa.Column("qr_state", sa.String(12), nullable=True))
    op.add_column("recharge_attempts", sa.Column("qr_ciphertext", sa.Text(), nullable=True))
    op.add_column("recharge_attempts", sa.Column("receipt_key", sa.String(64), nullable=True))
    op.create_unique_constraint("uq_recharge_attempts_receipt_key", "recharge_attempts", ["receipt_key"])


def downgrade() -> None:
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM payment_gateways WHERE alipay_mode <> 'REDIRECT' LIMIT 1")) or db.scalar(
        sa.text("SELECT 1 FROM recharge_attempts WHERE qr_state IS NOT NULL OR receipt_key IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError("已有二维码网关或支付尝试，请保留 096 表结构和支持二维码的后端")
    op.drop_constraint("uq_recharge_attempts_receipt_key", "recharge_attempts", type_="unique")
    op.drop_column("recharge_attempts", "receipt_key")
    op.drop_column("recharge_attempts", "qr_ciphertext")
    op.drop_column("recharge_attempts", "qr_state")
    op.drop_column("payment_gateways", "alipay_mode")
