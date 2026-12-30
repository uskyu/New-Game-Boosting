"""一张本站充值单对应有限次收银台尝试。浏览器信号只作诊断，不参与入账。"""

import asyncio
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.payment_gateway import PaymentGateway
from app.models.payment_setting import PaymentSetting
from app.models.recharge import RechargeAttempt, RechargeOrder, RechargeStatus
from app.schemas.recharge import RechargeActionResponse, RechargeEvent
from app.services import payment_qr, epay_service, payment_gateway_service, recharge_query_service as queries

MAX_ATTEMPTS = 6
RETRY_INTERVAL = timedelta(seconds=5)
CLIENT_ERRORS = {"INVALID_PARAMS": "PAY-002", "TIMEOUT": "PAY-003", "SUBMIT_ERROR": "PAY-004"}


def now_utc() -> datetime:
    # MySQL DATETIME 是秒级；显式截断，避免写库时四舍五入到下一秒。
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


async def purge_expired_codes(db: AsyncSession) -> None:
    ended = select(RechargeOrder.id).where(
        (RechargeOrder.expires_at <= now_utc()) | (RechargeOrder.status != RechargeStatus.PENDING)
    )
    await db.execute(update(RechargeAttempt).where(
        RechargeAttempt.qr_ciphertext.is_not(None), RechargeAttempt.order_id.in_(ended),
    ).values(qr_ciphertext=None).execution_options(synchronize_session=False))


def _device(request: Request) -> str:
    ua = request.headers.get("user-agent", "").lower()
    if "android" in ua or "harmonyos" in ua:
        platform = "安卓"
    elif "iphone" in ua or "ipad" in ua:
        platform = "iOS"
    else:
        platform = "桌面或其他"
    return platform + (" · 微信内置" if "micromessenger" in ua else " · 浏览器")


def qr_checkout(order: RechargeOrder, gateway: PaymentGateway) -> bool:
    # 模式随首笔尝试固定，后台切换仅影响新充值单，不改变旧单的路由指纹。
    if order.attempts:
        return order.attempts[0].qr_state is not None
    return (order.payment_method == "alipay" and gateway.alipay_mode == "QR") or (
        order.payment_method == "wxpay" and gateway.wxpay_mode == "QR"
    )


def _validate_callback(request: Request, notify_url: str) -> None:
    origin = urlsplit(notify_url)
    site = f"{origin.scheme}://{origin.netloc}"
    if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password
            or (origin.netloc != request.url.netloc and site not in settings.cors_origins)):
        raise HTTPException(400, detail={"code": "PAY-007", "message": "站内收银台需要可信的 HTTPS 回调地址"})


def issue_attempt(
    order: RechargeOrder, gateway: PaymentGateway, request: Request, notify_url: str, return_url: str,
) -> tuple[str | None, dict[str, str] | None]:
    # 首次沿用原协议；之后用独立前缀，避免与其他本站主单号混淆。
    number = order.trade_no if not order.attempts else epay_service.generate_trade_no(order.user_id, prefix="RCP")
    try:
        fingerprint = queries.gateway_fingerprint(gateway)
        qr = qr_checkout(order, gateway)
        if qr:
            require_qr_client(request, order.payment_method)
            payment_gateway_service.resolve_mapi_url(gateway)
            _validate_callback(request, notify_url)
            pay_url, params = None, None
        else:
            pay_url, params = epay_service.build_purchase(
                submit_url=payment_gateway_service.resolve_submit_url(gateway),
                partner_id=gateway.merchant_id, key=gateway.secret_key,
                pay_type=order.payment_method, out_trade_no=number,
                name=f"账户充值 {epay_service.format_money(order.amount)}元", money=order.amount,
                notify_url=notify_url, return_url=return_url,
            )
    except (payment_gateway_service.GatewayAddressError, epay_service.EpayError) as exc:
        raise HTTPException(400, detail={"code": "PAY-007", "message": "支付通道配置异常，请联系管理员"}) from exc
    order.attempts.append(RechargeAttempt(
        sequence=len(order.attempts) + 1, trade_no=number, gateway_fingerprint=fingerprint,
        attempt_id=uuid4().hex, device=_device(request), attempted_at=now_utc(),
        qr_state="ISSUING" if qr else None,
    ))
    return pay_url, params


def blocked_attempt(order: RechargeOrder) -> RechargeAttempt | None:
    # 多次送单中只要还有未核清的异常，就不能重新展示后续付款码。
    # 码支付已确认的浮动报价不是异常；金额冲突、旧异常和未下发二维码的失败
    # 尝试仍须拦截，避免在金额未核清时继续展示付款码。
    for attempt in reversed(order.attempts):
        if (attempt.qr_mismatch == "money" and attempt.qr_state == "READY"
                and attempt.qr_quoted_amount is not None and order.payable_amount is not None
                and attempt.qr_quoted_amount >= order.amount
                and attempt.qr_quoted_amount == order.payable_amount):
            continue
        if attempt.last_error == "PAY-011" or attempt.qr_mismatch:
            return attempt
    return None


def require_qr_client(request: Request, method: str) -> None:
    # 老前端将所有二维码标成支付宝，不向它发微信码，也不代它改走外部跳转。
    if method == "wxpay" and request.query_params.get("wxpay_qr") != "1":
        raise HTTPException(409, detail={"code": "PAY-013", "message": "此页面版本不支持微信扫码，请刷新后再试。"})


def can_resume(order: RechargeOrder, setting: PaymentSetting | None) -> bool:
    gateway = order.gateway
    return bool(
        setting and setting.enabled and order.status == RechargeStatus.PENDING
        and order.expires_at and order.expires_at > now_utc() and order.attempts
        and (len(order.attempts) < MAX_ATTEMPTS or order.attempts[-1].qr_state == "READY")
        and blocked_attempt(order) is None
        and not any(a.needs_review for a in order.attempts)
        and gateway and gateway.enabled and gateway.is_configured and order.payment_method in gateway.enabled_method_types
    )


async def record_event(db: AsyncSession, user_id: int, trade_no: str, payload: RechargeEvent) -> None:
    attempt = await db.scalar(
        select(RechargeAttempt).join(RechargeOrder)
        .where(RechargeOrder.user_id == user_id, RechargeOrder.trade_no == trade_no,
               RechargeAttempt.attempt_id == payload.attempt_id)
        .with_for_update()
    )
    if not attempt:
        raise HTTPException(404, detail="未找到这次支付记录")
    now = now_utc()
    if attempt.qr_state:
        return
    if payload.event == "SUBMIT":
        attempt.submitted_at = attempt.submitted_at or now
    elif payload.event == "PAGEHIDE":
        attempt.left_at = attempt.left_at or now
    elif payload.event == "RETURN":
        attempt.returned_at = attempt.returned_at or now
    elif not attempt.last_error:
        attempt.last_error = CLIENT_ERRORS[payload.event]
        attempt.error_at = now


async def _owned_order(db: AsyncSession, user_id: int, trade_no: str, *, lock: bool = False) -> RechargeOrder:
    stmt = select(RechargeOrder).where(RechargeOrder.user_id == user_id, RechargeOrder.trade_no == trade_no)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    order = await db.scalar(stmt)
    if order is None:
        raise HTTPException(404, detail="充值订单不存在")
    return order


def _reply(order: RechargeOrder, message: str, code: str | None = None, **kwargs) -> RechargeActionResponse:
    return RechargeActionResponse(
        trade_no=order.trade_no, status=order.status, expires_at=order.expires_at,
        checkout_mode="QR" if order.attempts and order.attempts[0].qr_state else "REDIRECT",
        payable_amount=order.payable_amount,
        message=message, code=code, **kwargs,
    )


def _finished(order: RechargeOrder) -> RechargeActionResponse:
    if order.status == RechargeStatus.SUCCESS:
        return _reply(order, "充值已到账，请勿再次付款")
    return _reply(order, "此充值单已结束，请勿继续付款", "PAY-006")


QR_ERRORS = {
    "PAY-009": "支付平台未能返回付款码，请先检查支付状态，勿重复付款。",
    "PAY-010": "该通道暂未提供对应支付方式的官方付款码，请联系管理员核对。",
    "PAY-011": "支付平台返回的订单信息不一致，请联系管理员核对。",
}


def mismatch_message(order: RechargeOrder, attempt: RechargeAttempt) -> str:
    if attempt.qr_mismatch == "money":
        price = attempt.qr_quoted_amount
        if order.payable_amount is not None and price is not None and price != order.payable_amount:
            return (f"充值面额 ¥{order.amount:.2f}，已确认应付 ¥{order.payable_amount:.2f}，"
                    f"支付平台返回 ¥{price:.2f}。金额不一致，已暂停付款。请联系管理员核对，勿重复支付。")
        if price is not None and price != order.amount:
            return (f"充值金额 ¥{order.amount:.2f}，支付平台返回 ¥{price:.2f}。"
                    "金额不一致，已暂停付款。请联系管理员核对，勿重复支付。")
        return "支付平台返回的金额无法核实，已暂停付款，请联系管理员核对。"
    return QR_ERRORS["PAY-011"]


async def issue_qr(db: AsyncSession, order: RechargeOrder, request: Request) -> RechargeActionResponse:
    from app.services.recharge_service import build_notify_urls

    attempt = order.attempts[-1]
    number, owner, trade_no = attempt.trade_no, order.user_id, order.trade_no
    gateway = order.gateway
    attempt.submitted_at = now_utc()
    # 先持久化唯一送单号，确保先到的真实回调可找到订单，网络期间不持有锁。
    await db.commit()
    result = await payment_qr.request_code(
        gateway, number, order.amount, build_notify_urls(request)[0], method=order.payment_method,
    )
    order = await _owned_order(db, owner, trade_no, lock=True)
    current = order.attempts[-1]
    if order.status != RechargeStatus.PENDING:
        if current.trade_no == number and current.paid_at:
            if result.provider_no and current.provider_no != result.provider_no:
                current.needs_review = True
                current.last_error, current.error_at = "PAY-011", now_utc()
                current.qr_mismatch = "trade_no"
            if result.quoted_amount is not None and current.qr_quoted_amount is None:
                current.qr_quoted_amount = result.quoted_amount
                if order.payable_amount is None:
                    order.payable_amount = result.quoted_amount
            current.qr_state = "PAID"
        return _finished(order)
    if current.trade_no != number or current.qr_state != "ISSUING":
        return _reply(order, "支付尝试已变更，请检查原单", "PAY-008")
    current.provider_no = result.provider_no
    if result.error:
        current.qr_state = "FAILED"
        current.last_error, current.error_at = result.error, now_utc()
        current.qr_mismatch, current.qr_quoted_amount = result.mismatch, result.quoted_amount
        message = mismatch_message(order, current) if result.error == "PAY-011" else QR_ERRORS[result.error]
        return _reply(order, message, result.error, can_pay=result.error == "PAY-009")
    if result.quoted_amount is not None:
        if order.payable_amount is not None and result.quoted_amount != order.payable_amount:
            current.qr_state = "FAILED"
            current.last_error, current.error_at = "PAY-011", now_utc()
            current.qr_mismatch, current.qr_quoted_amount = "money", result.quoted_amount
            return _reply(order, mismatch_message(order, current), "PAY-011", checkout_blocked=True)
        # 码支付浮动金额就是该笔实际应付金额，后续查单/回调/入账都按它核对。
        order.payable_amount = result.quoted_amount
        current.qr_quoted_amount = result.quoted_amount
    current.qr_mismatch = None
    current.last_error = None
    current.error_at = None
    current.qr_ciphertext = result.ciphertext
    current.qr_state = "READY"
    await db.commit()
    # 与重开走同一个查单闸门：首次展示前也须核实商户、金额、方式和流水。
    return await checkout_action(db, owner, trade_no, request, resume=True, verify_only=number)


async def _show_qr(db: AsyncSession, order: RechargeOrder) -> RechargeActionResponse:
    attempt = order.attempts[-1]
    ciphertext = await db.scalar(select(RechargeAttempt.qr_ciphertext).where(
        RechargeAttempt.order_id == order.id, RechargeAttempt.sequence == attempt.sequence,
    ))
    image = await asyncio.to_thread(payment_qr.render_image, ciphertext, order.payment_method)
    if not image:
        return _reply(order, "付款码不可用，请联系管理员核对原单", "PAY-010")
    if order.expires_at <= now_utc():
        return _reply(order, "支付入口已过期，请勿继续付款", "PAY-006")
    label = "微信" if order.payment_method == "wxpay" else "支付宝"
    return _reply(order, f"请使用{label}扫码", can_pay=True, qr_image=image, attempt_id=attempt.attempt_id)


async def checkout_action(
    db: AsyncSession, user_id: int, trade_no: str, request: Request, *, resume: bool,
    verify_only: str | None = None,
) -> RechargeActionResponse:
    from app.services.recharge_service import build_notify_urls

    order = await _owned_order(db, user_id, trade_no)
    if order.status != RechargeStatus.PENDING:
        return _finished(order)
    if not order.attempts or not order.expires_at:
        return _reply(order, "历史订单不支持续付，已付款请联系管理员核对", "PAY-006")
    if resume and order.expires_at <= now_utc():
        return _reply(order, "支付入口已过期，已付款仍可检查到账状态", "PAY-006")
    gateway = order.gateway
    if not gateway or not gateway.is_configured:
        return _reply(order, "原支付通道不可用，已付款请联系管理员核对", "PAY-007")
    latest = order.attempts[-1]
    if verify_only and (latest.trade_no != verify_only or latest.qr_state != "READY"):
        return _reply(order, "原单状态已变化，请重新核对", "PAY-005")
    if resume and latest.qr_state:
        require_qr_client(request, order.payment_method)
    if resume and not gateway.enabled:
        return _reply(order, "原支付通道已停用，请勿继续付款", "PAY-007")
    if (
        resume and latest.qr_state != "READY" and not blocked_attempt(order)
        and now_utc() - latest.attempted_at < RETRY_INTERVAL
    ):
        return _reply(order, "刚刚发起了支付，请稍候再试", "PAY-008", can_pay=True)
    if resume:
        setting = await db.get(PaymentSetting, 1)
        if not setting or not setting.enabled or order.payment_method not in gateway.enabled_method_types:
            return _reply(order, "充值或原支付通道已暂停，请勿继续付款", "PAY-007")

    # 释放数据库连接后再访问网关。返回时重锁主单、重新读取尝试集合和配置，
    # 防止另一个标签页已发起续付，或回调/人工处理已改变状态。
    await db.commit()
    try:
        results = await queries.query_attempts(order, gateway)
    except payment_gateway_service.GatewayAddressError:
        return _reply(order, "原支付通道配置异常，请联系管理员核对", "PAY-007")
    order = await _owned_order(db, user_id, trade_no, lock=True)
    # 即使本地已有一笔成功，也要登记并发查到的另一笔真实付款，交给管理端核对。
    if order.status != RechargeStatus.PENDING and not any(
        item.outcome == queries.QueryOutcome.PAID for item in results.values()
    ):
        return _finished(order)
    gateway = order.gateway
    valid = queries.accepted_fingerprints(gateway) if gateway else set()
    if not order.attempts or any(a.gateway_fingerprint not in valid for a in order.attempts):
        return _reply(order, "原支付通道配置已变更，请联系管理员核对", "PAY-007")
    # 查单与取码响应可能并发，锁外未绑定的流水须与锁内最新值再比一次。
    for attempt in order.attempts:
        result = results.get(attempt.trade_no)
        if (attempt.qr_state and attempt.provider_no and result
                and result.outcome in (queries.QueryOutcome.PAID, queries.QueryOutcome.UNPAID)
                and str((result.upstream or {}).get("trade_no")) != attempt.provider_no):
            results[attempt.trade_no] = queries.QueryResult(queries.QueryOutcome.ERROR, "付款流水不一致", mismatch="trade_no")
    outcome = await queries.apply_attempt_results(db, order, results, interactive=True)
    if order.status != RechargeStatus.PENDING:
        return _finished(order)
    latest = order.attempts[-1]
    blocked = blocked_attempt(order)
    if blocked:
        code = "PAY-011" if blocked.last_error == "PAY-011" else "PAY-005"
        return _reply(order, mismatch_message(order, blocked), code, checkout_blocked=True)
    if set(results) != {attempt.trade_no for attempt in order.attempts}:
        return _reply(order, "已在其他页面发起支付，请先核对状态", "PAY-008", can_pay=True)
    if outcome.outcome not in (queries.QueryOutcome.UNPAID, queries.QueryOutcome.NOT_FOUND):
        return _reply(order, "暂时无法确认支付状态，请勿重复付款，稍后核对或联系客服", "PAY-005")
    if order.expires_at <= now_utc():
        return _reply(order, "暂未确认到账，支付入口已过期；如已扣款请联系管理员", "PAY-006")
    if latest.qr_state == "ISSUING" and now_utc() - latest.attempted_at < timedelta(seconds=30):
        return _reply(order, "正在获取二维码，请稍后重新打开原单", "PAY-008", can_pay=True)
    if latest.qr_state == "READY" and results[latest.trade_no].outcome != queries.QueryOutcome.UNPAID:
        return _reply(order, "暂时无法核实付款码，请稍后检查状态", "PAY-005")
    if len(order.attempts) >= MAX_ATTEMPTS and latest.qr_state != "READY":
        return _reply(order, "本单已达到支付尝试上限，请先核对扣款记录或联系客服", "PAY-008")
    setting = await db.scalar(
        select(PaymentSetting).where(PaymentSetting.id == 1)
        .with_for_update(read=True).execution_options(populate_existing=True)
    )
    if not can_resume(order, setting):
        return _reply(order, "充值或原支付通道已暂停，请勿继续付款", "PAY-007")
    if not resume:
        return _reply(order, "暂未确认付款；如已扣款，请勿重复支付", can_pay=True)
    if latest.qr_state == "READY":
        return await _show_qr(db, order)
    if verify_only or (latest.qr_state and results[latest.trade_no].outcome != queries.QueryOutcome.NOT_FOUND):
        return _reply(order, "上游已生成订单但付款码不可用，请勿重复付款，请联系客服", "PAY-005")
    pay_url, params = issue_attempt(order, gateway, request, *build_notify_urls(request))
    await db.flush()
    if order.attempts[-1].qr_state:
        return await issue_qr(db, order, request)
    return _reply(order, "正在打开收银台", can_pay=True, attempt_id=order.attempts[-1].attempt_id,
                  pay_url=pay_url, params=params)
