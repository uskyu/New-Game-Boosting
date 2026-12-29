"""发单人自己的优先接单名单。精确查找复用 /blacklist/lookup 的权限和限频。"""

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.api.deps import CurrentUser, DatabaseSession
from app.models.publisher_priority import PublisherPriority
from app.models.user import User, UserRole
from app.schemas.blacklist import PublisherBlacklistLookupResponse as BoosterBrief
from app.services.blacklist_service import ensure_can_manage_blacklist, is_user_blacklisted

router = APIRouter(prefix="/priority-boosters", tags=["优先接单"])


class PriorityTarget(BaseModel):
    user_id: int = Field(gt=0)


@router.get("", response_model=list[BoosterBrief])
async def list_mine(db: DatabaseSession, current_user: CurrentUser):
    await ensure_can_manage_blacklist(db, current_user)
    results = await db.execute(
        select(User.id, User.username, User.avatar_url)
        .join(PublisherPriority, PublisherPriority.booster_id == User.id)
        .where(PublisherPriority.publisher_id == current_user.id)
        .order_by(PublisherPriority.created_at.desc(), User.id.desc())
    )
    return results.mappings().all()


@router.post("", response_model=BoosterBrief)
async def add(payload: PriorityTarget, db: DatabaseSession, current_user: CurrentUser):
    await ensure_can_manage_blacklist(db, current_user)
    owner = current_user.id
    await db.execute(select(User.id).where(User.id == owner).with_for_update())
    target = await db.get(User, payload.user_id)
    if not target or target.id == owner or target.role == UserRole.ADMIN or not target.is_active or not target.can_accept:
        raise HTTPException(400, "该用户不可设为优先接单打手")
    if await is_user_blacklisted(db, owner, target.id, for_update=True):
        raise HTTPException(400, "该用户已在黑名单中，请先解除拉黑")
    ids = (await db.scalars(select(PublisherPriority.booster_id).where(
        PublisherPriority.publisher_id == owner,
    ).with_for_update())).all()
    if target.id not in ids:
        if len(ids) >= 500:
            raise HTTPException(400, "优先接单名单最多 500 人")
        db.add(PublisherPriority(publisher_id=owner, booster_id=target.id))
        await db.flush()
    return BoosterBrief(id=target.id, username=target.username, avatar_url=target.avatar_url)


@router.delete("/{booster_id}", status_code=204)
async def remove(booster_id: int, db: DatabaseSession, current_user: CurrentUser) -> Response:
    await ensure_can_manage_blacklist(db, current_user)
    await db.execute(delete(PublisherPriority).where(
        PublisherPriority.publisher_id == current_user.id, PublisherPriority.booster_id == booster_id,
    ))
    return Response(status_code=204)
