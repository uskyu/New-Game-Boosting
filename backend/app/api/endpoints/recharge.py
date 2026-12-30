"""充值（易支付）用户侧接口与异步回调。

- ``/wallet/recharge/config`` 读取充值入口配置（不含商户密钥）
- ``/wallet/recharge``        创建充值订单并返回表单或本站支付二维码
- ``/wallet/recharge/mine``   我的充值记录
- ``/wallet/recharge/notify`` 易支付回调（**公开无鉴权**，返回纯文本 success/fail）
"""

import logging
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import PlainTextResponse

from app.api.deps import CurrentUser, DatabaseSession
from app.api.rate_limit import enforce_user_limit
from app.models.recharge import RechargeStatus
from app.schemas.recharge import (
    RechargeActionResponse,
    RechargeEvent,
    PayMethodOption,
    RechargeConfigResponse,
    RechargeCreateRequest,
    RechargeCreateResponse,
    RechargeListResponse,
    RechargeResponse,
)
from app.services import payment_gateway_service, recharge_checkout, recharge_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/wallet/recharge", tags=["充值"])


@router.get(
    "/config",
    response_model=RechargeConfigResponse,
    summary="获取充值配置",
    description="返回充值是否开启、可用支付方式与最低充值金额；不包含任何商户密钥。",
)
async def get_recharge_config(
    current_user: CurrentUser,
    db: DatabaseSession,
) -> RechargeConfigResponse:
    setting = await recharge_service.get_or_create_payment_setting(db)
    gateway = await payment_gateway_service.get_active_gateway(db)
    enabled = recharge_service.is_recharge_enabled(setting, gateway)
    methods = recharge_service.enabled_pay_methods(gateway) if enabled else []
    return RechargeConfigResponse(
        enabled=enabled,
        pay_methods=[PayMethodOption(**m) for m in methods],
        min_amount=setting.min_amount,
        alipay_mode=gateway.alipay_mode if gateway and enabled else "REDIRECT",
        wxpay_mode=gateway.wxpay_mode if gateway and enabled else "REDIRECT",
    )


@router.post(
    "",
    response_model=RechargeCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="发起充值",
    description="按网关及支付方式返回外部提交表单或站内收银台。",
)
async def create_recharge(
    payload: RechargeCreateRequest,
    request: Request,
    response: Response,
    current_user: CurrentUser,
    db: DatabaseSession,
) -> RechargeCreateResponse:
    response.headers["Cache-Control"] = "no-store"
    enforce_user_limit(current_user.id, "recharge_create", 12, 60, code="PAY-008")
    # 管理员同样可以充值（便于联调与测试），不做角色限制
    order, pay_url, params = await recharge_service.create_recharge_order(
        db,
        user=current_user,
        amount=payload.amount,
        payment_method=payload.payment_method,
        request=request,
    )
    first = order.attempts[0]
    if first.qr_state:
        attempt_id = first.attempt_id
        result = await recharge_checkout.issue_qr(db, order, request)
        return RechargeCreateResponse(
            **result.model_dump(exclude={"attempt_id"}), amount=order.amount, attempt_id=attempt_id,
        )
    return RechargeCreateResponse(
        trade_no=order.trade_no,
        amount=order.amount,
        status=order.status,
        message="正在打开收银台",
        can_pay=True,
        payable_amount=order.payable_amount,
        expires_at=order.expires_at,
        attempt_id=first.attempt_id,
        pay_url=pay_url,
        params=params,
    )


@router.post("/{trade_no}/check", summary="核对本人原充值单的所有支付尝试")
async def check_recharge(
    trade_no: str, request: Request, response: Response, current_user: CurrentUser, db: DatabaseSession,
) -> RechargeActionResponse:
    return await _checkout_action(db, current_user.id, trade_no, request, response, resume=False)


@router.post("/{trade_no}/resume", summary="核对后重开本站充值单，优先复用有效付款码")
async def resume_recharge(
    trade_no: str, request: Request, response: Response, current_user: CurrentUser, db: DatabaseSession,
) -> RechargeActionResponse:
    return await _checkout_action(db, current_user.id, trade_no, request, response, resume=True)


async def _checkout_action(db, user_id, trade_no, request, response, *, resume):
    response.headers["Cache-Control"] = "no-store"
    enforce_user_limit(user_id, "recharge_check", 12, 60, code="PAY-008")
    return await recharge_checkout.checkout_action(db, user_id, trade_no, request, resume=resume)


@router.post("/{trade_no}/events", status_code=204, summary="仅记录浏览器跳转信号，不修改订单状态")
async def record_checkout_event(
    trade_no: str, payload: RechargeEvent, current_user: CurrentUser, db: DatabaseSession,
) -> Response:
    enforce_user_limit(current_user.id, "recharge_event", 60, 60, code="PAY-008")
    await recharge_checkout.record_event(db, current_user.id, trade_no, payload)
    return Response(status_code=204)


@router.get(
    "/mine",
    response_model=RechargeListResponse,
    summary="我的充值记录",
    description="分页获取当前登录用户的充值记录（时间倒序）",
)
async def list_my_recharges(
    current_user: CurrentUser,
    db: DatabaseSession,
    page: Annotated[int, Query(ge=1, description="页码")] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description="每页数量")] = 20,
) -> RechargeListResponse:
    orders, total = await recharge_service.list_user_recharges(
        db,
        user_id=current_user.id,
        page=page,
        page_size=page_size,
    )
    setting = await recharge_service.get_or_create_payment_setting(db)
    items = []
    for order in orders:
        item = RechargeResponse.model_validate(order)
        item.can_pay = recharge_checkout.can_resume(order, setting)
        if order.attempts and order.attempts[0].qr_state:
            item.checkout_mode = "QR"
            blocked = recharge_checkout.blocked_attempt(order)
            if order.status == RechargeStatus.PENDING and blocked:
                item.checkout_warning = recharge_checkout.mismatch_message(order, blocked)
        items.append(item)
    return RechargeListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=recharge_service._pages(total, page_size),
    )


@router.api_route(
    "/notify",
    methods=["GET", "POST"],
    summary="易支付回调",
    description="易支付异步通知入口。公开访问，校验签名后幂等入账，返回纯文本 success/fail。",
    include_in_schema=False,
)
async def recharge_notify(
    request: Request,
    db: DatabaseSession,
) -> PlainTextResponse:
    if request.method == "POST":
        try:
            form = await request.form()
        except Exception:
            logger.warning("Recharge notify: failed to parse POST form")
            return PlainTextResponse("fail")
        params = {key: str(value) for key, value in form.items()}
    else:
        params = {key: str(value) for key, value in request.query_params.items()}

    if not params:
        logger.warning("Recharge notify: empty params")
        return PlainTextResponse("fail")

    try:
        ok = await recharge_service.handle_notify(db, params=params)
    except HTTPException:
        raise
    except Exception:
        await db.rollback()
        logger.exception("Recharge notify processing failed")
        return PlainTextResponse("fail")

    return PlainTextResponse("success" if ok else "fail")
