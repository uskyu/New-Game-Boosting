"""发单人私有优先接单名单。"""

from sqlalchemy import ForeignKey, Index
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class PublisherPriority(TimestampMixin, Base):
    __tablename__ = "publisher_priorities"
    __table_args__ = (Index("ix_priority_booster_publisher", "booster_id", "publisher_id"),)

    publisher_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    booster_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
