"""管理员单独限制用户新申请提现；NULL 为未限制。"""

from alembic import op
import sqlalchemy as sa

revision = "095_withdrawal_ban"
down_revision = "094_priority_boosters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("withdrawal_ban_reason", sa.String(200), nullable=True))


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT 1 FROM users WHERE withdrawal_ban_reason IS NOT NULL LIMIT 1")):
        raise RuntimeError("仍有禁止提现的账号，不得降级丢失限制")
    op.drop_column("users", "withdrawal_ban_reason")
