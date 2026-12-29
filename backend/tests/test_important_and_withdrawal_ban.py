"""通知分组及独立提现限制。"""

from sqlalchemy import select

from app.models.feature_audit import FeatureAudit
from app.models.notification import Notification, NotificationType
from tests.conftest import auth_header, setup_test_payment_password
from tests.test_payment_password import STATUS, WITHDRAWAL


async def test_important_channel_is_scoped(client, registered_user, booster_user, db_session):
    me = auth_header(registered_user)
    for user in (registered_user, booster_user):
        for kind in (NotificationType.AFTERSALES_CREATED, NotificationType.AFTERSALES_RESOLVED):
            db_session.add(Notification(user_id=user["user"]["id"], type=kind, title="售后", content="测试"))
    await db_session.commit()
    resp = await client.get("/notifications", params={"channel": "important"}, headers=me)
    assert resp.json()["total"] == 1
    assert resp.json()["items"][0]["type"] == "AFTERSALES_CREATED"
    assert (await client.post("/notifications/read-all?channel=normal", headers=me)).status_code == 200
    counts = (await client.get("/notifications/unread-count", headers=me)).json()
    assert counts == {"count": 1, "important_count": 1}
    assert (await client.post("/notifications/read-all?channel=important", headers=me)).json()["count"] == 1
    assert (await client.get("/notifications/unread-count", headers=me)).json()["count"] == 0
    assert (await client.get("/notifications/unread-count", headers=auth_header(booster_user))).json()["important_count"] == 1
    assert (await client.post("/notifications/read-all?channel=invalid", headers=me)).status_code == 422


async def test_ban_before_freeze_and_lift(client, registered_user, admin_user, db_session):
    me, admin = auth_header(registered_user), auth_header(admin_user)
    uid = registered_user["user"]["id"]
    path = f"/admin/users/{uid}/withdrawal-restriction"
    reason = "收款账户待核实"
    body = {"banned": True, "reason": reason}
    await setup_test_payment_password(client, registered_user)
    await client.post(f"/admin/wallets/{uid}/adjust", json={"amount": "60", "reason": "测试"}, headers=admin)
    assert (await client.patch(path, json=body, headers=me)).status_code == 403
    assert (await client.patch(path, json={**body, "reason": "  "}, headers=admin)).status_code == 422
    assert (await client.patch(path, json=body, headers=admin)).status_code == 200
    assert (await client.get(STATUS, headers=me)).json()["withdrawal_ban_reason"] == reason
    before = (await client.get("/wallet", headers=me)).json()
    denied = await client.post("/withdrawals", headers=me, json=WITHDRAWAL)
    assert denied.status_code == 403 and reason in denied.json()["detail"]["message"]
    after = (await client.get("/wallet", headers=me)).json()
    for key in ("available_balance", "frozen_balance"):
        assert before[key] == after[key]
    assert (await client.get("/withdrawals/mine", headers=me)).json()["total"] == 0
    assert (await client.patch(path, json={"banned": False}, headers=admin)).status_code == 200
    assert (await client.post("/withdrawals", headers=me, json=WITHDRAWAL)).status_code == 201
    audits = (await db_session.scalars(select(FeatureAudit).where(
        FeatureAudit.feature == "withdrawal_banned", FeatureAudit.target_user_id == uid,
    ).order_by(FeatureAudit.id))).all()
    assert [row.new_value for row in audits] == [True, False]
    assert audits[0].reason == reason
    assert (await client.patch(path, json=body, headers=admin)).status_code == 200
    assert (await client.get("/withdrawals/mine", headers=me)).json()["total"] == 1
