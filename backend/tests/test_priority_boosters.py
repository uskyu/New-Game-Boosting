"""名单、优先期以及公开时刻的权限边界。"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.api.notification_utils import release_due_orders
from app.models.notification import Notification, NotificationType
from app.models.order import Order
from app.services import priority_service
from app.services.connection_manager import connection_manager
from tests.conftest import auth_header
from tests.test_publisher_blacklist import _accept, _add_blacklist, _hall_ids

BASE = "/priority-boosters"


async def publish(client, publisher, **kw):
    payload = dict(game_name="王者荣耀", current_rank="钻石", target_rank="王者", title="优先接单测试",
                   price="10.00", max_claims=2, boss_contact="Test-001", priority_seconds=120)
    return await client.post("/orders/create", json={**payload, **kw}, headers=auth_header(publisher))


async def add(client, owner, target):
    return await client.post(BASE, headers=auth_header(owner), json={"user_id": target["user"]["id"]})


async def test_personal_list_is_private_idempotent_and_block_wins(client, admin_user, registered_user, booster_user):
    me = auth_header(admin_user)
    other = auth_header(registered_user)
    uid = booster_user["user"]["id"]
    assert (await client.get(BASE)).status_code == 401
    assert (await publish(client, admin_user)).status_code == 400
    assert (await add(client, admin_user, admin_user)).status_code == 400
    for _ in range(2):
        item = (await add(client, admin_user, booster_user)).json()
        assert item["id"] == uid and "email" not in item
    assert (await client.get(BASE, headers=other)).json() == []
    assert (await client.delete(f"{BASE}/{uid}", headers=other)).status_code == 204
    assert len((await client.get(BASE, headers=me)).json()) == 1
    assert (await publish(client, admin_user, designated_booster_id=uid, max_claims=1)).status_code == 400
    for seconds in (-1, 0.5, 86401, True):
        assert (await publish(client, admin_user, priority_seconds=seconds)).status_code == 422
    assert (await _add_blacklist(client, admin_user, uid)).status_code == 200
    assert (await client.get(BASE, headers=me)).json() == []
    assert (await add(client, admin_user, booster_user)).status_code == 400


async def test_exclusive_order_not_public_until_release(
    client, admin_user, registered_user, booster_user, db_session, monkeypatch,
):
    vip, other = (who["user"]["id"] for who in (booster_user, registered_user))

    async def online():
        return {vip, other}

    monkeypatch.setattr(connection_manager, "online_user_ids", online)
    assert (await add(client, admin_user, booster_user)).status_code == 200
    created = await publish(client, admin_user)
    assert created.status_code == 201, created.text
    order_id = created.json()["id"]
    assert created.json()["priority_until"].endswith("Z")
    url = f"/orders/{order_id}"
    outsider = auth_header(registered_user)
    assert order_id in await _hall_ids(client, booster_user)
    assert order_id not in await _hall_ids(client, registered_user)
    assert (await client.get(url, headers=outsider)).status_code == 403
    assert (await _accept(client, order_id, registered_user)).status_code == 403
    assert (await client.get(url, headers=auth_header(booster_user))).status_code == 200
    assert (await client.get("/search/", params={"q": "王者荣耀"})).json()["orders"]["total"] == 0
    notifications = select(Notification.user_id).where(
        Notification.ref_id == order_id, Notification.type == NotificationType.SYSTEM_ANNOUNCEMENT,
    )
    assert (await db_session.scalars(notifications)).all() == [vip]
    await db_session.execute(update(Order).where(Order.id == order_id).values(
        priority_until=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1),
    ))
    await db_session.commit()
    # 即使后台任务尚未运行，权限也已经按时间切换。
    assert order_id in await _hall_ids(client, registered_user)
    await release_due_orders()
    await release_due_orders()
    await db_session.rollback()
    assert sorted((await db_session.scalars(notifications)).all()) == sorted([vip, other])


def test_priority_clock_uses_public_release_not_creation():
    created = datetime(2026, 12, 29, 12)
    order = Order(created_at=created, priority_until=created + timedelta(seconds=30))
    start = created.replace(tzinfo=timezone.utc)
    assert priority_service.opens_at(order, 20, start) == start
    assert priority_service.opens_at(order, 20, start + timedelta(seconds=30)) == start + timedelta(seconds=50)
    order.priority_until = None
    assert priority_service.opens_at(order, 20, start) == start + timedelta(seconds=20)
