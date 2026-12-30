"""站内收银台：模拟商户，所有外部请求均由测试拦截。"""

import asyncio
import base64
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import func, select, update

from app.models.recharge import RechargeAttempt, RechargeOrder
from app.models.wallet import WalletTransaction
from app.services import payment_qr, epay_service, recharge_checkout, recharge_query_service as queries
from tests.conftest import auth_header
from tests.test_payment_gateways import _create, _payload
from tests.test_recharge import EPAY_ID, EPAY_KEY, NOTIFY_PATH, _notify_params

BASE = "/wallet/recharge"
ADDRESS = "https://www.mazfu.com/xpay/epay"
URI = "https://qr.alipay.com/local-unit-test"
WX_URI = "weixin://wxpay/bizpayurl/up?pr=UnitTest&groupid=00"


@pytest.fixture
async def merchant(client, admin_user, monkeypatch):
    admin = auth_header(admin_user)
    await client.put("/admin/payment/settings", headers=admin, json={"enabled": True, "min_amount": 10})
    fields = dict(merchant_id=EPAY_ID, secret_key=EPAY_KEY, append_submit_php=True, submit_url=ADDRESS,
                  query_url=ADDRESS, alipay_mode="QR")
    gw = await _create(client, admin_user, **fields)
    state = dict(count=0, gateway=gw, fields=fields, response={}, lookup={}, seen={}, methods={})

    async def post(url, form):
        assert url == ADDRESS + "/mapi.php"
        assert epay_service.generate_sign(form, EPAY_KEY) == form["sign"]
        assert form["notify_url"].endswith("/api/v1/wallet/recharge/notify")
        assert form["type"] in {"alipay", "wxpay"} and form["device"] == "pc"
        state["methods"][form["out_trade_no"]] = form["type"]
        state["count"] += 1
        state["seen"][form["out_trade_no"]] = form["money"]
        uri = WX_URI if form["type"] == "wxpay" else URI
        return {"code": 1, "qrcode": uri, "urlscheme": "alipays://test", "trade_no": "mockup",
                "money": form["money"], **state["response"]}

    async def lookup(url, params):
        assert url == ADDRESS + "/api.php"
        no = params["out_trade_no"]
        return {"code": 1, "out_trade_no": no, "pid": EPAY_ID, "trade_no": "mockup", "status": 0,
                "type": state["methods"].get(no, "alipay"), "money": state["seen"].get(no, "10.00"), **state["lookup"]}, ""

    monkeypatch.setattr(payment_qr, "_post", post)
    monkeypatch.setattr(queries, "_fetch_upstream", lookup)
    return state


async def buy(client, user, method="alipay", amount=10):
    return await client.post(BASE, params={"wxpay_qr": 1}, headers={**auth_header(user), "Origin": "https://test"},
                             json={"payment_method": method, "amount": amount})


async def test_mode_is_per_gateway_and_compatible(client, merchant, admin_user, registered_user):
    admin = auth_header(admin_user)
    edit = "/admin/payment/gateways/" + str(merchant["gateway"]["id"])
    fields = _payload(**merchant["fields"])
    assert merchant["gateway"]["alipay_mode"] == "QR"
    for patch in ({"submit_url": "https://www.mazfu.com.invalid/xpay/epay"},
                  {"query_url": "https://api.kpt5.com/xpay/epay/api.php"}, {"alipay_enabled": False}):
        assert (await client.put(edit, headers=admin, json={**fields, **patch})).status_code == 400
    assert (await client.put(edit, headers=admin, json={**fields, "alipay_mode": "AUTO"})).status_code == 422
    fields.pop("alipay_mode")
    fields.pop("secret_key")
    assert (await client.put(edit, headers=admin, json=fields)).json()["alipay_mode"] == "QR"
    assert (await buy(client, registered_user, amount=1)).status_code == 400
    wx = (await buy(client, registered_user, "wxpay")).json()
    assert wx["checkout_mode"] == "REDIRECT" and wx["params"]["type"] == "wxpay"
    assert not wx["qr_image"] and merchant["count"] == 0


async def test_reopen_after_mode_change_preserves_qr_and_credits_once(
    client, merchant, registered_user, booster_user, admin_user, db_session,
):
    me = auth_header(registered_user)
    r = await buy(client, registered_user)
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    data = r.json()
    assert data["checkout_mode"] == "QR" and not data["params"] and not data["pay_url"]
    assert base64.b64decode(data["qr_image"].split(",")[1]).startswith(b"\x89PNG")
    assert all(secret not in r.text for secret in (URI, "alipays://", EPAY_KEY, "sign_type"))
    trade = data["trade_no"]
    url = f"{BASE}/{trade}"
    listing = await client.get(BASE + "/mine", headers=me)
    assert "qr_image" not in listing.text and "qr_ciphertext" not in listing.text
    assert (await client.post(url + "/resume", headers=auth_header(booster_user))).status_code == 404
    edit = "/admin/payment/gateways/" + str(merchant["gateway"]["id"])
    fields = {**merchant["fields"], "alipay_mode": "REDIRECT"}
    assert (await client.put(edit, json=_payload(**fields), headers=auth_header(admin_user))).status_code == 200
    reopened = await asyncio.gather(*(client.post(url + "/resume", headers=me) for _ in range(2)))
    assert all(resp.json()["qr_image"] == data["qr_image"] for resp in reopened)
    assert (await buy(client, registered_user)).json()["checkout_mode"] == "REDIRECT"
    assert merchant["count"] == 1
    bad = _notify_params(trade, "10.00", epay_trade_no="wrong")
    assert (await client.post(NOTIFY_PATH, data=bad)).text == "fail"
    merchant["lookup"] = {"status": 1}
    assert (await client.post(url + "/check", headers=me)).json()["status"] == "SUCCESS"
    assert (await client.post(NOTIFY_PATH, data=_notify_params(trade, "10", epay_trade_no="mockup"))).text == "success"
    assert not (await client.post(url + "/resume", headers=me)).json()["qr_image"]
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == 10
    assert await db_session.scalar(select(func.count(WalletTransaction.id)).where(WalletTransaction.recharge_order_id.is_not(None))) == 1
    assert await db_session.scalar(select(RechargeAttempt.qr_ciphertext).where(RechargeAttempt.trade_no == trade)) is None


@pytest.mark.parametrize("response,lookup,code", [
    ({"qrcode": None, "payurl": "https://example.com"}, {}, "PAY-010"),
    ({"qrcode": "https://qr.alipay.com@untrusted.invalid/abc"}, {}, "PAY-010"),
    ({"qrcode": "https://qr.alipay.com.invalid/a"}, {}, "PAY-010"),
    ({"data": {"code": -1}}, {}, "PAY-009"),
    ({"data": {"trade_no": "overridden"}}, {}, "PAY-011"),
    ({"money": "20.00"}, {}, "PAY-011"), ({"pid": "wrong"}, {}, "PAY-011"),
    ({}, {"trade_no": "different"}, "PAY-005"), ({}, {"money": "0.00"}, "PAY-005"),
    ({}, {"pid": "other"}, "PAY-005"), ({}, {"type": "wxpay"}, "PAY-005"),
])
async def test_untrusted_response_never_displays_or_redirects(client, merchant, registered_user, response, lookup, code):
    merchant.update(response=response, lookup=lookup)
    reply = (await buy(client, registered_user)).json()
    assert reply["code"] == code and reply["status"] == "PENDING"
    assert not reply["qr_image"] and not reply["pay_url"] and not reply["params"]
    assert merchant["count"] == 1


async def test_timeout_never_blindly_reissues(client, merchant, registered_user, monkeypatch):
    async def timeout(*args):
        merchant["count"] += 1
        raise httpx.ReadTimeout("example")
    monkeypatch.setattr(payment_qr, "_post", timeout)
    monkeypatch.setattr(recharge_checkout, "RETRY_INTERVAL", timedelta(0))
    reply = (await buy(client, registered_user)).json()
    assert reply["code"] == "PAY-009" and not reply["params"]
    merchant["lookup"] = {"code": 404}
    retry = await client.post(f"{BASE}/{reply['trade_no']}/resume", headers=auth_header(registered_user))
    assert retry.json()["code"] == "PAY-005" and merchant["count"] == 1


async def test_expiry_blocks_code_but_not_late_payment(client, merchant, registered_user, db_session):
    reply = (await buy(client, registered_user)).json()
    trade = reply["trade_no"]
    await db_session.execute(update(RechargeOrder).where(RechargeOrder.trade_no == trade).values(
        expires_at=recharge_checkout.now_utc() - timedelta(seconds=1)))
    await db_session.commit()
    expired = (await client.post(f"{BASE}/{trade}/resume", headers=auth_header(registered_user))).json()
    assert expired["code"] == "PAY-006" and expired["qr_image"] is None
    assert (await client.post(NOTIFY_PATH, data=_notify_params(trade, "10", epay_trade_no="mockup"))).text == "success"
    assert Decimal((await client.get("/wallet", headers=auth_header(registered_user))).json()["available_balance"]) == 10


async def test_qr_protected_against_reuse_across_orders(client, merchant, registered_user, db_session):
    first = (await buy(client, registered_user)).json()["trade_no"]
    second = (await buy(client, registered_user)).json()["trade_no"]
    assert first != second
    for no, expected in ((first, "success"), (second, "fail")):
        form = _notify_params(no, "10.00", epay_trade_no="mockup")
        assert (await client.post(NOTIFY_PATH, data=form)).text == expected
    assert Decimal((await client.get("/wallet", headers=auth_header(registered_user))).json()["available_balance"]) == 10
    attempt = await db_session.scalar(select(RechargeAttempt).where(RechargeAttempt.trade_no == second))
    assert attempt.needs_review and attempt.last_error == "PAY-012" and not attempt.paid_at


async def test_qr_callback_must_sign_status_and_provider(client, merchant, registered_user):
    no = (await buy(client, registered_user)).json()["trade_no"]
    partial = dict(pid=EPAY_ID, type="alipay", out_trade_no=no, money="10.00", name="测试",
                   notify_url="https://test/notify", return_url="https://test/return")
    form = epay_service.generate_params(partial, EPAY_KEY)
    form.update(trade_no="mockup", trade_status="TRADE_SUCCESS")
    assert (await client.post(NOTIFY_PATH, data=form)).text == "fail"
    assert Decimal((await client.get("/wallet", headers=auth_header(registered_user))).json()["available_balance"]) == 0


async def test_early_callback_while_qr_is_being_issued(client, merchant, registered_user, db_session, monkeypatch):
    original = payment_qr._post

    async def callback_first(url, form):
        payload = _notify_params(form["out_trade_no"], "10", epay_trade_no="paid-first")
        assert (await client.post(NOTIFY_PATH, data=payload)).text == "success"
        return await original(url, form)

    monkeypatch.setattr(payment_qr, "_post", callback_first)
    r = (await buy(client, registered_user)).json()
    assert r["status"] == "SUCCESS" and not r["qr_image"]
    a = await db_session.scalar(select(RechargeAttempt).where(RechargeAttempt.trade_no == r["trade_no"]))
    assert a.needs_review and a.provider_no == "paid-first" and a.last_error == "PAY-011"


async def test_disabled_gateway_blocks_reopening_not_late_callback(client, merchant, registered_user, admin_user):
    no = (await buy(client, registered_user)).json()["trade_no"]
    other = await _create(client, admin_user)
    admin = auth_header(admin_user)
    assert (await client.post(f"/admin/payment/gateways/{other['id']}/activate", headers=admin)).status_code == 200
    old = merchant["gateway"]["id"]
    assert (await client.put(f"/admin/payment/gateways/{old}", headers=admin,
                             json=_payload(**merchant["fields"], enabled=False))).status_code == 200
    r = (await client.post(f"{BASE}/{no}/resume", headers=auth_header(registered_user))).json()
    assert r["code"] == "PAY-007" and not r["qr_image"]
    assert (await client.post(NOTIFY_PATH, data=_notify_params(no, "10", epay_trade_no="mockup"))).text == "success"
