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
    merchant["response"] = {"money": "10.02"}
    merchant["lookup"] = {"money": "10.02"}
    data = (await buy(client, registered_user, "wxpay")).json()
    no = data["trade_no"]
    assert (await _modes(client, merchant, admin_user, wxpay_mode="REDIRECT")).status_code == 200
    url = f"{BASE}/{no}/resume"
    assert (await client.post(url, headers=me)).status_code == 409
    reopened = (await client.post(url, headers=me, params={"wxpay_qr": 1})).json()
    assert reopened["qr_image"] == data["qr_image"] and merchant["count"] == 1
    form = _notify_params(no, "10.00", epay_trade_no="mockup")
    assert (await client.post(NOTIFY_PATH, data=form)).text == "fail"
    for price, expected in (("9.999", "fail"), ("10.02", "success"), ("10.02", "success"), ("10.00", "fail")):
        assert (await client.post(NOTIFY_PATH, data=_wechat_notify(no, price))).text == expected
    other = (await buy(client, registered_user)).json()["trade_no"]
    assert (await client.post(NOTIFY_PATH, data=_notify_params(other, "10", epay_trade_no="mockup"))).text == "fail"
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == Decimal("10.02")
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


async def test_quoted_price_float_is_accepted_and_credited_at_paid_amount(
    client, merchant, admin_user, registered_user, db_session,
):
    me = auth_header(registered_user)
    merchant["response"] = {"money": "10.01"}
    merchant["lookup"] = {"money": "10.01"}
    result = (await buy(client, registered_user)).json()
    assert result["checkout_mode"] == "QR" and result["qr_image"] and result["status"] == "PENDING"
    assert Decimal(str(result["payable_amount"])) == Decimal("10.01")
    trade = result["trade_no"]
    url = BASE + "/" + trade
    reopened = (await client.post(url + "/resume", headers=me)).json()
    assert reopened["qr_image"] == result["qr_image"] and Decimal(str(reopened["payable_amount"])) == Decimal("10.01")
    mine = (await client.get(BASE + "/mine", headers=me)).json()["items"][0]
    assert not mine.get("checkout_warning") and Decimal(str(mine["payable_amount"])) == Decimal("10.01") and mine["can_pay"]
    merchant["lookup"] = {"money": "10.01", "status": 1}
    assert (await client.post(url + "/check", headers=me)).json()["status"] == "SUCCESS"
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == Decimal("10.01")
    row = await db_session.scalar(select(WalletTransaction).where(WalletTransaction.recharge_order_id == mine["id"]))
    assert Decimal(str(row.amount)) == Decimal("10.01")


async def test_quoted_price_below_order_or_conflicting_callback_is_rejected(
    client, merchant, registered_user, db_session,
):
    me = auth_header(registered_user)
    merchant["response"] = {"money": "9.99"}
    low = (await buy(client, registered_user)).json()
    assert low["code"] == "PAY-011" and not low["qr_image"]
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == 0

    merchant["response"] = {"money": "10.03"}
    merchant["lookup"] = {"money": "10.03"}
    ok = (await buy(client, registered_user)).json()
    assert ok["qr_image"] and Decimal(str(ok["payable_amount"])) == Decimal("10.03")
    no = ok["trade_no"]
    assert (await client.post(NOTIFY_PATH, data=_notify_params(no, "10.02", epay_trade_no="mockup"))).text == "fail"
    assert (await client.post(NOTIFY_PATH, data=_notify_params(no, "10.03", epay_trade_no="mockup"))).text == "success"
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == Decimal("10.03")
    assert await db_session.scalar(select(func.count(WalletTransaction.id)).where(WalletTransaction.recharge_order_id.is_not(None))) == 1


async def test_confirmed_float_conflict_blocks_and_recovers_when_quote_matches_again(
    client, merchant, registered_user, db_session,
):
    me = auth_header(registered_user)
    order = {"amount": 10}
    merchant["response"] = {"money": "10.01"}
    merchant["lookup"] = {"money": "10.01"}
    created = (await buy(client, registered_user)).json()
    assert created["qr_image"] and Decimal(str(created["payable_amount"])) == Decimal("10.01")
    trade = created["trade_no"]
    url = BASE + "/" + trade

    merchant["lookup"] = {"money": "10.02"}
    conflict = (await client.post(url + "/check", headers=me)).json()
    assert conflict["can_pay"] is False and conflict["checkout_blocked"] is True
    assert "10.01" in conflict["message"] and "10.02" in conflict["message"]
    assert (await client.post(NOTIFY_PATH, data=_notify_params(trade, "10.02", epay_trade_no="mockup"))).text == "fail"
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == 0

    merchant["lookup"] = {"money": "10.01"}
    recovered = (await client.post(url + "/resume", headers=me)).json()
    assert recovered["qr_image"] == created["qr_image"] and recovered["can_pay"] is True
    assert Decimal(str(recovered["payable_amount"])) == Decimal("10.01")
    merchant["lookup"] = {"money": "10.01", "status": 1}
    assert (await client.post(url + "/check", headers=me)).json()["status"] == "SUCCESS"
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == Decimal("10.01")
    assert await db_session.scalar(select(func.count(WalletTransaction.id)).where(
        WalletTransaction.recharge_order_id.is_not(None))) == 1


async def test_legacy_attempt_quote_drives_callback_credit(
    client, merchant, registered_user, db_session,
):
    from app.models.recharge import RechargeOrder
    me = auth_header(registered_user)
    merchant["response"] = {"money": "10.03"}
    merchant["lookup"] = {"money": "10.03"}
    created = (await buy(client, registered_user)).json()
    assert created["qr_image"]
    trade = created["trade_no"]
    await db_session.execute(update(RechargeOrder).where(RechargeOrder.trade_no == trade).values(
        payable_amount=None))
    await db_session.commit()
    assert (await client.post(NOTIFY_PATH, data=_notify_params(trade, "10.03", epay_trade_no="mockup"))).text == "success"
    assert Decimal((await client.get("/wallet", headers=me)).json()["available_balance"]) == Decimal("10.03")
    row = await db_session.scalar(select(WalletTransaction).where(
        WalletTransaction.recharge_order_id.is_not(None)))
    assert Decimal(str(row.amount)) == Decimal("10.03")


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

async def test_early_callback_with_float_before_code_response_credits_paid_amount(client, merchant, registered_user, db_session, monkeypatch):
    original = merchant  # fixture's _post post response; wrap via payment_qr._post
    from app.services import payment_qr
    original_post = payment_qr._post

    async def callback_first(url, form):
        from tests.test_recharge import _notify_params
        amount = '10.02'
        payload = _notify_params(form['out_trade_no'], amount, epay_trade_no='mockup')
        assert (await client.post(NOTIFY_PATH, data=payload)).text == 'success'
        result = await original_post(url, form)
        result['money'] = amount
        return result

    monkeypatch.setattr(payment_qr, '_post', callback_first)
    me = auth_header(registered_user)
    result = (await buy(client, registered_user)).json()
    assert result['status'] == 'SUCCESS' and not result['qr_image']
    assert Decimal((await client.get('/wallet', headers=me)).json()['available_balance']) == Decimal('10.02')
    row = await db_session.scalar(select(WalletTransaction).where(WalletTransaction.recharge_order_id.is_not(None)))
    assert Decimal(str(row.amount)) == Decimal('10.02')
