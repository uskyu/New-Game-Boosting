"""一张本站充值单对应有限次收银台尝试。浏览器信号只作诊断，不参与入账。"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment_gateway import PaymentGateway
from app.models.payment_setting import PaymentSetting
from app.models.recharge import RechargeAttempt, RechargeOrder, RechargeStatus
from app.schemas.recharge import RechargeActionResponse, RechargeEvent
from app.services import epay_service, payment_gateway_service, recharge_query_service as queries

MAX_ATTEMPTS = 6
RETRY_INTERVAL = timedelta(seconds=5)
CLIENT_ERRORS = {"INVALID_PARAMS": "PAY-002", "TIMEOUT": "PAY-003", "SUBMIT_ERROR": "PAY-004"}


def now_utc() -> datetime:
    # MySQL DATETIME 是秒级；显式截断，避免写库时四舍五入到下一秒。
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _device(request: Request) -> str:
    ua = request.headers.get("user-agent", "").lower()
    if "android" in ua or "harmonyos" in ua:
        platform = "安卓"
    elif "iphone" in ua or "ipad" in ua:
        platform = "iOS"
    else:
        platform = "桌面或其他"
    return platform + (" · 微信内置" if "micromessenger" in ua else " · 浏览器")


def issue_attempt(
    order: RechargeOrder, gateway: PaymentGateway, request: Request, notify_url: str, return_url: str,
) -> tuple[str, dict[str, str]]:
    # 首次沿用原协议；之后用独立前缀，避免与其他本站主单号混淆。
    number = order.trade_no if not order.attempts else epay_service.generate_trade_no(order.user_id, prefix="RCP")
    try:
        fingerprint = queries.gateway_fingerprint(gateway)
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
    ))
    return pay_url, params


def can_resume(order: RechargeOrder, setting: PaymentSetting | None) -> bool:
    gateway = order.gateway
    return bool(
        setting and setting.enabled and order.status == RechargeStatus.PENDING
        and order.expires_at and order.expires_at > now_utc() and 0 < len(order.attempts) < MAX_ATTEMPTS
        and gateway and gateway.is_configured and order.payment_method in gateway.enabled_method_types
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
        message=message, code=code, **kwargs,
    )


def _finished(order: RechargeOrder) -> RechargeActionResponse:
    if order.status == RechargeStatus.SUCCESS:
        return _reply(order, "充值已到账，请勿再次付款")
    return _reply(order, "此充值单已结束，请勿继续付款", "PAY-006")


async def checkout_action(
    db: AsyncSession, user_id: int, trade_no: str, request: Request, *, resume: bool,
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
    if resume and now_utc() - order.attempts[-1].attempted_at < RETRY_INTERVAL:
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
    outcome = await queries.apply_attempt_results(db, order, results, interactive=True)
    if order.status != RechargeStatus.PENDING:
        return _finished(order)
    if set(results) != {attempt.trade_no for attempt in order.attempts}:
        return _reply(order, "已在其他页面发起支付，请先核对状态", "PAY-008", can_pay=True)
    if outcome.outcome not in (queries.QueryOutcome.UNPAID, queries.QueryOutcome.NOT_FOUND):
        return _reply(order, "暂时无法确认支付状态，请勿重复付款，稍后核对或联系客服", "PAY-005")
    if order.expires_at <= now_utc():
        return _reply(order, "暂未确认到账，支付入口已过期；如已扣款请联系管理员", "PAY-006")
    if len(order.attempts) >= MAX_ATTEMPTS:
        return _reply(order, "本单已达到支付尝试上限，请先核对扣款记录或联系客服", "PAY-008")
    setting = await db.scalar(
        select(PaymentSetting).where(PaymentSetting.id == 1)
        .with_for_update(read=True).execution_options(populate_existing=True)
    )
    if not can_resume(order, setting):
        return _reply(order, "充值或原支付通道已暂停，请勿继续付款", "PAY-007")
    if not resume:
        return _reply(order, "暂未确认付款；如已扣款，请勿重复支付", can_pay=True)
    pay_url, params = issue_attempt(order, gateway, request, *build_notify_urls(request))
    await db.flush()
    return _reply(order, "正在打开收银台", can_pay=True, attempt_id=order.attempts[-1].attempt_id,
                  pay_url=pay_url, params=params)
