"""优先接单：名单只影响限时公开范围和等待，不豁免其他资格。"""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.order import Order
from app.models.publisher_blacklist import PublisherBlacklist
from app.models.publisher_priority import PublisherPriority
from app.models.user import User, UserRole


def utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def is_exclusive(order, now: datetime) -> bool:
    until = getattr(order, "priority_until", None)
    return until is not None and utc(until) > now


def hall_scope(user: User, now: datetime):
    public = or_(Order.priority_until.is_(None), Order.priority_until <= now)
    if not user.can_accept or user.role == UserRole.ADMIN:
        return public
    return public | exists(select(PublisherPriority.booster_id).where(
        PublisherPriority.publisher_id == Order.user_id,
        PublisherPriority.booster_id == user.id,
    ))


async def ensure_available(db: AsyncSession, order, booster_id: int, *, lock: bool = False) -> None:
    if not is_exclusive(order, datetime.now(timezone.utc)):
        return
    stmt = select(PublisherPriority.booster_id).where(
        PublisherPriority.publisher_id == order.user_id, PublisherPriority.booster_id == booster_id,
    )
    if lock:
        stmt = stmt.with_for_update(read=True)
    if await db.scalar(stmt) is None:
        raise HTTPException(403, "该订单暂未对你开放")


async def validate_window(db: AsyncSession, publisher_id: int, seconds: int, designated: int | None,
                          deadline: datetime | None) -> None:
    if not seconds:
        return
    if designated is not None:
        raise HTTPException(400, "指定接单不能同时启用优先接单")
    if deadline and utc(deadline) <= datetime.now(timezone.utc) + timedelta(seconds=seconds):
        raise HTTPException(400, "优先接单时长须短于订单剩余时间")
    eligible = select(PublisherPriority.booster_id).join(User, User.id == PublisherPriority.booster_id).where(
        PublisherPriority.publisher_id == publisher_id,
        User.is_active.is_(True), User.can_accept.is_(True), User.role != UserRole.ADMIN,
        ~exists(select(PublisherBlacklist.id).where(
            PublisherBlacklist.publisher_id == publisher_id,
            PublisherBlacklist.blocked_user_id == User.id,
        )),
    ).limit(1)
    if await db.scalar(eligible) is None:
        raise HTTPException(400, "优先名单中没有可接单打手，请先添加或将时长设为 0")


def opens_at(order, wait_seconds: int, now: datetime) -> datetime:
    if is_exclusive(order, now):
        return utc(order.created_at)
    start = getattr(order, "priority_until", None) or order.created_at
    return utc(start) + timedelta(seconds=wait_seconds)
