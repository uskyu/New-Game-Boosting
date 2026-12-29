"""一张本站充值单、多次支付尝试：只使用测试库和模拟网关。"""

import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update

from app.models.payment_gateway import PaymentGateway
from app.models.recharge import RechargeAttempt, RechargeOrder
from app.models.wallet import WalletTransaction
from app.services import recharge_checkout as checkout
from app.services import recharge_query_service as queries
from tests.conftest import auth_header
from tests.test_recharge import EPAY_ID, NOTIFY_PATH, _configure, _create_order, _notify_params

BASE = "/wallet/recharge"


@pytest.fixture
async def purchase(client, admin_user, registered_user, monkeypatch):
    await _configure(client, admin_user, checkout_minutes=30)
    order = await _create_order(client, registered_user)
    monkeypatch.setattr(checkout, "RETRY_INTERVAL", timedelta(0))
    monkeypatch.setattr(queries, "_fetch_upstream", _unpaid)
    return order


async def _unpaid(url, params):
    return {"code": 1, "pid": EPAY_ID, "out_trade_no": params["out_trade_no"], "status": 0, "money": "100.00"}, ""


def action(order, name="resume"):
    return f"{BASE}/{order['trade_no']}/{name}"


async def _record(client, admin_user, q):
    response = await client.get("/admin/payment/recharges", params={"q": q}, headers=auth_header(admin_user))
    assert response.status_code == 200
    assert response.json()["total"] == 1
    return response.json()["items"][0]


async def test_reissue_only_changes_provider_number(client, purchase, registered_user, admin_user):
    me = auth_header(registered_user)
    retry = await client.post(action(purchase), headers=me)
    assert retry.status_code == 200
    assert retry.headers["cache-control"] == "no-store"
    data = retry.json()
    assert data["trade_no"] == purchase["trade_no"] and data["expires_at"] == purchase["expires_at"]
    assert data["attempt_id"] != purchase["attempt_id"]
    number = data["params"]["out_trade_no"]
    assert number.startswith("RCP") and number != purchase["trade_no"]
    assert data["params"]["money"] == purchase["params"]["money"] == "100.00"
    check = (await client.post(action(purchase, "check"), headers=me)).json()
    assert check["can_pay"] and not check["params"]
    mine = (await client.get(BASE + "/mine", headers=me)).json()
    assert mine["total"] == 1 and mine["items"][0]["can_pay"]
    assert not {"params", "attempt_id", "attempts", "sign"}.intersection(mine["items"][0])
    record = await _record(client, admin_user, number)
    assert [a["trade_no"] for a in record["attempts"]] == [purchase["trade_no"], number]
    assert "gateway_fingerprint" not in str(record) and "attempt_id" not in str(record)


async def test_event_is_private_and_never_credits(client, purchase, registered_user, booster_user, admin_user):
    me, other = auth_header(registered_user), auth_header(booster_user)
    evt = {"attempt_id": purchase["attempt_id"], "event": "TIMEOUT"}
    for name in ("check", "resume", "events"):
        body = evt if name == "events" else None
        assert (await client.post(action(purchase, name), json=body)).status_code == 401
        assert (await client.post(action(purchase, name), json=body, headers=other)).status_code == 404
    for data in (dict(evt, event="PAID"), dict(evt, url="sensitive"), {"event": "RETURN"}):
        assert (await client.post(action(purchase, "events"), json=data, headers=me)).status_code == 422
    retry = (await client.post(action(purchase), headers=me)).json()
    for event in ("TIMEOUT", "TIMEOUT", "SUBMIT", "PAGEHIDE", "RETURN"):
        resp = await client.post(action(purchase, "events"), headers=me, json=dict(evt, event=event))
        assert resp.status_code == 204
    record = await _record(client, admin_user, retry["trade_no"])
    old, new = record["attempts"]
    assert old["last_error"] == "PAY-003" and old["left_at"] and old["returned_at"]
    assert not new["last_error"] and not new["left_at"] and record["status"] == "PENDING"


@pytest.mark.parametrize("first", [0, 1])
async def test_late_and_duplicate_success_only_credit_once(
    client, purchase, registered_user, admin_user, db_session, first,
):
    me = auth_header(registered_user)
    retry = (await client.post(action(purchase), headers=me)).json()
    numbers = [purchase["trade_no"], retry["params"]["out_trade_no"]]
    for index in (first, first, 1 - first, 1 - first):
        resp = await client.post(NOTIFY_PATH, data=_notify_params(numbers[index], "100.00", epay_trade_no=f"p-{index}"))
        assert resp.text == "success"
    record = await _record(client, admin_user, numbers[1])
    assert record["epay_trade_no"] == f"p-{first}"
    assert record["status"] == "SUCCESS" and '"sign"' not in record["notify_payload"]
    assert [a["needs_review"] for a in record["attempts"]] == [first == 1, first == 0]
    assert all(a["paid_at"] for a in record["attempts"])
    assert (await client.post(action(purchase), headers=me)).json()["params"] is None
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == 100
    assert await db_session.scalar(select(func.count()).select_from(WalletTransaction).where(
        WalletTransaction.recharge_order_id == record["id"]
    )) == 1


async def test_checkout_deadline_is_a_snapshot_not_an_accounting_close(
    client, purchase, registered_user, admin_user, db_session,
):
    me = auth_header(registered_user)
    for minutes in (0, 1441, 1.5, True):
        r = await client.put("/admin/payment/settings", headers=auth_header(admin_user), json={"checkout_minutes": minutes})
        assert r.status_code == 422
    await _configure(client, admin_user, checkout_minutes=5)
    assert (await _configure(client, admin_user))["checkout_minutes"] == 5
    mine = (await client.get(BASE + "/mine", headers=me)).json()["items"][0]
    assert mine["expires_at"] == purchase["expires_at"]
    await db_session.execute(update(RechargeOrder).where(RechargeOrder.id == mine["id"]).values(
        expires_at=checkout.now_utc() - timedelta(seconds=5)))
    await db_session.commit()
    assert not (await client.get(BASE + "/mine", headers=me)).json()["items"][0]["can_pay"]
    expired = (await client.post(action(purchase), headers=me)).json()
    assert expired["code"] == "PAY-006" and expired["status"] == "PENDING" and not expired["params"]
    assert (await client.post(NOTIFY_PATH, data=_notify_params(purchase["trade_no"], "100"))).text == "success"
    assert (await client.post(action(purchase, "check"), headers=me)).json()["status"] == "SUCCESS"


@pytest.mark.parametrize("patch", [
    {"code": 0, "msg": "密钥错误"}, {"code": 7, "msg": "请稍后再试"}, {"code": 1, "status": 3},
    {"code": 1, "status": 1, "money": "0.01"}, {"code": 1, "status": 0, "out_trade_no": "different"},
    {"code": 1, "status": 0, "pid": "different"}, {"code": 1, "status": 1, "money": "100", "type": "wxpay"},
    None,
])
async def test_ambiguous_results_do_not_issue_or_credit(client, purchase, registered_user, monkeypatch, db_session, patch):
    async def lookup(url, params):
        if patch is None:
            raise asyncio.TimeoutError
        data, _ = await _unpaid(url, params)
        return {**data, **patch}, ""
    monkeypatch.setattr(queries, "_fetch_upstream", lookup)
    data = (await client.post(action(purchase), headers=auth_header(registered_user))).json()
    assert data["code"] == "PAY-005" and data["status"] == "PENDING" and not data["params"]
    assert await db_session.scalar(select(func.count()).select_from(RechargeAttempt)) == 1


async def test_parallel_resume_and_callback_in_flight(client, purchase, registered_user, monkeypatch):
    me = auth_header(registered_user)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def delayed(url, params):
        calls.append(params["out_trade_no"])
        if len(calls) == 2:
            started.set()
        await release.wait()
        return await _unpaid(url, params)

    monkeypatch.setattr(queries, "_fetch_upstream", delayed)
    jobs = [asyncio.create_task(client.post(action(purchase), headers=me)) for _ in range(2)]
    await asyncio.wait_for(started.wait(), 4)
    release.set()
    replies = await asyncio.gather(*jobs)
    assert sum(bool(r.json().get("params")) for r in replies) == 1
    assert sum(r.json().get("code") == "PAY-008" for r in replies) == 1
    calls.clear()
    release.clear()
    started.clear()
    again = asyncio.create_task(client.post(action(purchase), headers=me))
    await asyncio.wait_for(started.wait(), 4)
    notify = await client.post(NOTIFY_PATH, data=_notify_params(purchase["trade_no"], "100"))
    release.set()
    assert notify.text == "success"
    data = (await again).json()
    assert data["status"] == "SUCCESS" and not data["params"]


@pytest.mark.parametrize("source", ["check", "resume", "admin", "scheduled"])
async def test_retry_recovery_by_any_query_path(
    client, purchase, registered_user, admin_user, db_session, monkeypatch, source,
):
    me = auth_header(registered_user)
    retry = (await client.post(action(purchase), headers=me)).json()
    number = retry["params"]["out_trade_no"]

    async def lookup(url, params):
        if params["out_trade_no"] == number:
            return {"code": 1, "status": 1, "money": "100", "pid": EPAY_ID,
                    "out_trade_no": number, "trade_no": "UPSTREAM-PAID"}, ""
        return {"code": 0, "msg": "没有找到订单"}, ""
    monkeypatch.setattr(queries, "_fetch_upstream", lookup)
    if source == "admin":
        record = await _record(client, admin_user, number)
        r = await client.post(f"/admin/payment/recharges/{record['id']}/sync", headers=auth_header(admin_user))
        assert r.json()["result"] == "PAID"
    elif source == "scheduled":
        info = await queries.sync_pending_recharges(db_session, older_than_minutes=0)
        await db_session.commit()
        assert info["paid"] == 1
    else:
        data = (await client.post(action(purchase, source), headers=me)).json()
        assert data["status"] == "SUCCESS" and not data["params"]
    record = await _record(client, admin_user, number)
    assert len(record["attempts"]) == 2 and record["attempts"][1]["query_result"] == "PAID"
    assert record["epay_trade_no"] == "UPSTREAM-PAID"
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == 100


async def test_switch_turned_off_during_lookup(client, purchase, registered_user, admin_user, monkeypatch):
    async def turn_off(url, params):
        await _configure(client, admin_user, enabled=False)
        return await _unpaid(url, params)

    monkeypatch.setattr(queries, "_fetch_upstream", turn_off)
    result = (await client.post(action(purchase), headers=auth_header(registered_user))).json()
    assert result["code"] == "PAY-007" and not result["params"]


async def test_mazfu_legacy_attempt_can_resume_then_reconcile(client, purchase, registered_user, db_session, monkeypatch):
    base = "https://www.mazfu.com/xpay/epay"
    legacy = queries._routing_digest(base + "/submit.php", base, EPAY_ID)
    await db_session.execute(update(PaymentGateway).where(PaymentGateway.is_active.is_(True)).values(
        submit_url=base, query_url=base))
    await db_session.execute(update(RechargeAttempt).where(RechargeAttempt.trade_no == purchase["trade_no"]).values(
        gateway_fingerprint=legacy))
    await db_session.commit()

    async def lookup(url, params):
        assert url == base + "/api.php"
        if params["out_trade_no"] == purchase["trade_no"]:
            return {"code": 0, "msg": "没有找到订单信息"}, ""
        return await _unpaid(url, params)

    monkeypatch.setattr(queries, "_fetch_upstream", lookup)
    me = auth_header(registered_user)
    retry = (await client.post(action(purchase), headers=me)).json()
    assert retry["params"]["out_trade_no"].startswith("RCP")
    assert (await client.post(action(purchase, "check"), headers=me)).json()["can_pay"]
    assert (await client.post(NOTIFY_PATH, data=_notify_params(purchase["trade_no"], "100"))).text == "success"
    assert (await client.post(action(purchase), headers=me)).json()["status"] == "SUCCESS"


async def test_global_switch_and_gateway_change(client, purchase, registered_user, admin_user):
    me = auth_header(registered_user)
    await _configure(client, admin_user, enabled=False)
    assert (await client.post(action(purchase), headers=me)).json()["code"] == "PAY-007"
    await _configure(client, admin_user, epay_id="9999")
    assert (await client.post(action(purchase), headers=me)).json()["code"] == "PAY-007"
