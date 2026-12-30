"""双渠道独立收银方式、报价诊断和存量付款保护。"""
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update

from app.models.recharge import RechargeAttempt
from app.models.wallet import WalletTransaction
from app.services import epay_service, payment_qr, recharge_checkout, recharge_query_service as queries
from tests.conftest import auth_header
from tests.test_alipay_checkout import BASE, URI, WX_URI, buy, merchant
from tests.test_payment_gateways import _payload
from tests.test_recharge import EPAY_ID, EPAY_KEY, NOTIFY_PATH, _notify_params


async def _modes(client, merchant, admin_user, **modes):
    path = f"/admin/payment/gateways/{merchant['gateway']['id']}"
    body = {**_payload(**merchant["fields"]), **modes}
    return await client.put(path, headers=auth_header(admin_user), json=body)


@pytest.mark.parametrize("ali,wx", [("REDIRECT", "QR"), ("QR", "REDIRECT"), ("QR", "QR"), ("REDIRECT", "REDIRECT")])
async def test_independent_channel_modes(client, merchant, admin_user, registered_user, ali, wx):
    saved = await _modes(client, merchant, admin_user, alipay_mode=ali, wxpay_mode=wx)
    assert saved.status_code == 200
    cfg = (await client.get(BASE + "/config", headers=auth_header(registered_user))).json()
    assert (cfg["alipay_mode"], cfg["wxpay_mode"]) == (ali, wx)
    for method, mode in (("alipay", ali), ("wxpay", wx)):
        order = (await buy(client, registered_user, method)).json()
        assert order["checkout_mode"] == mode
        if mode == "QR":
            assert order["qr_image"] and not order["params"] and not order["pay_url"]
            assert merchant["methods"][order["trade_no"]] == method
        else:
            assert not order["qr_image"] and order["params"]["type"] == method
    assert merchant["count"] == int(ali == "QR") + int(wx == "QR")


def _wechat_notify(no, price):
    return epay_service.generate_params({
        "pid": EPAY_ID, "type": "wxpay", "money": price, "out_trade_no": no,
        "trade_no": "mockup", "trade_status": "TRADE_SUCCESS",
    }, EPAY_KEY)


async def test_wxpay_old_client_and_cross_method_replay(client, merchant, admin_user, registered_user, db_session):
    assert (await _modes(client, merchant, admin_user, wxpay_mode="QR", wxpay_enabled=False)).status_code == 400
    assert (await _modes(client, merchant, admin_user, wxpay_mode="QR")).status_code == 200
    old = await _modes(client, merchant, admin_user, alipay_mode="QR")
    assert old.json()["wxpay_mode"] == "QR"
    me = auth_header(registered_user)
    legacy = await client.post(BASE, headers=me, json={"payment_method": "wxpay", "amount": 10})
    assert legacy.status_code == 409 and merchant["count"] == 0
    assert (await client.get(BASE + "/mine", headers=me)).json()["total"] == 0
    data = (await buy(client, registered_user, "wxpay")).json()
    no = data["trade_no"]
    assert (await _modes(client, merchant, admin_user, wxpay_mode="REDIRECT")).status_code == 200
    url = f"{BASE}/{no}/resume"
    assert (await client.post(url, headers=me)).status_code == 409
    reopened = (await client.post(url, headers=me, params={"wxpay_qr": 1})).json()
    assert reopened["qr_image"] == data["qr_image"] and merchant["count"] == 1
    form = _notify_params(no, "10.00", epay_trade_no="mockup")
    assert (await client.post(NOTIFY_PATH, data=form)).text == "fail"
    for price, expected in (("9.999", "fail"), ("10.02", "fail"), ("10", "success"), ("10.00", "success")):
        assert (await client.post(NOTIFY_PATH, data=_wechat_notify(no, price))).text == expected
    other = (await buy(client, registered_user)).json()["trade_no"]
    assert (await client.post(NOTIFY_PATH, data=_notify_params(other, "10", epay_trade_no="mockup"))).text == "fail"
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == 10
    assert await db_session.scalar(select(func.count(RechargeAttempt.receipt_key))) == 1


@pytest.mark.parametrize("uri,allowed", [
    (WX_URI, True), ("weixin://wxpay/bizpayurl?pr=Test2", True), (URI, False),
    ("weixin://other/bizpayurl?pr=test", False), ("weixin://wxpay/bizpayurl?pr=t&url=https://example.invalid", False),
    ("weixin://wxpay/bizpayurl?pr=", False), ("https://example.invalid/wechat", False),
])
def test_wechat_direct_code_only(uri, allowed):
    assert payment_qr._direct_qr(uri, "wxpay") is allowed
    if allowed:
        assert not payment_qr._direct_qr(uri, "alipay")


async def test_quoted_price_mismatch_persists_and_never_reissues(client, merchant, admin_user, registered_user):
    me = auth_header(registered_user)
    merchant["response"] = {"money": "10.02"}
    merchant["lookup"] = {"money": "10.02"}
    result = (await buy(client, registered_user)).json()
    assert result["code"] == "PAY-011" and "10.02" in result["message"] and not result["qr_image"]
    url = BASE + "/" + result["trade_no"]
    for action in ("/check", "/resume"):
        blocked = (await client.post(url + action, headers=me)).json()
        assert not blocked["can_pay"] and "10.02" in blocked["message"] and not blocked["qr_image"]
    assert merchant["count"] == 1
    mine = (await client.get(BASE + "/mine", headers=me)).json()["items"][0]
    assert "10.02" in mine["checkout_warning"] and "qr_mismatch" not in mine and not mine["can_pay"]
    rows = (await client.get("/admin/payment/recharges", headers=auth_header(admin_user))).json()["items"]
    attempt = rows[0]["attempts"][0]
    assert attempt["qr_mismatch"] == "money" and Decimal(attempt["qr_quoted_amount"]) == Decimal("10.02")
    assert "qr_ciphertext" not in attempt and not attempt["paid_at"]
    merchant["lookup"] = {"money": "9.999", "status": 1}
    assert (await client.post(url + "/check", headers=me)).json()["status"] == "PENDING"
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == 0


async def test_older_mismatch_still_blocks_latest_attempt(client, merchant, registered_user, monkeypatch):
    merchant["response"] = {"qrcode": None}
    first = (await buy(client, registered_user)).json()
    merchant["response"] = {}
    monkeypatch.setattr(recharge_checkout, "RETRY_INTERVAL", timedelta(0))
    original = queries._fetch_upstream
    problem = False

    async def lookup(url, fields):
        if fields["out_trade_no"] == first["trade_no"]:
            if problem:
                row, _ = await original(url, fields)
                return {**row, "money": "10.02"}, ""
            return {"code": 0, "msg": "没有找到订单信息"}, ""
        return await original(url, fields)

    monkeypatch.setattr(queries, "_fetch_upstream", lookup)
    me = {**auth_header(registered_user), "Origin": "https://test"}
    url = f"{BASE}/{first['trade_no']}/resume"
    assert (await client.post(url, headers=me)).json()["qr_image"]
    for problem in (True, False):
        denied = (await client.post(url, headers=me)).json()
        assert denied["checkout_blocked"] and not denied["qr_image"] and "10.02" in denied["message"]
    assert merchant["count"] == 2


async def test_historical_wxpay_receipt_cannot_be_reused(client, merchant, registered_user, db_session):
    first = (await buy(client, registered_user, "wxpay")).json()["trade_no"]
    assert (await client.post(NOTIFY_PATH, data=_wechat_notify(first, "10.00"))).text == "success"
    # 模拟 096 微信跳转单：原有实付流水存在，但尚未生成 receipt_key。
    await db_session.execute(update(RechargeAttempt).where(RechargeAttempt.trade_no == first).values(receipt_key=None))
    await db_session.commit()
    other = (await buy(client, registered_user)).json()["trade_no"]
    assert (await client.post(NOTIFY_PATH, data=_notify_params(other, "10", epay_trade_no="mockup"))).text == "fail"
    assert await db_session.scalar(select(func.count(WalletTransaction.id)).where(
        WalletTransaction.recharge_order_id.is_not(None))) == 1
