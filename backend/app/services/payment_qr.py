"""双渠道站内取码。只展示与订单渠道一致的支付宝直达码或微信 Native 付款码。"""

import asyncio
import base64
import io
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import urlsplit

import httpx
import qrcode

from app.core.security import decrypt_text, encrypt_text
from app.models.payment_gateway import PaymentGateway
from app.services import epay_service, payment_gateway_service


@dataclass(frozen=True)
class QrResult:
    ciphertext: str | None = field(default=None, repr=False)
    provider_no: str | None = None
    error: str | None = None
    mismatch: str | None = None
    quoted_amount: Decimal | None = None


def _direct_qr(value: object, method: str) -> bool:
    if not isinstance(value, str):
        return False
    if method == "wxpay":
        # 微信 Native 付款码有普通路径和 /up 变体；不接受任意唤起链接或网页地址。
        return bool(re.fullmatch(
            r"weixin://wxpay/bizpayurl(?:/up)?\?pr=[A-Za-z0-9_-]{1,512}(?:&groupid=[0-9]{1,16})?", value,
        ))
    if method != "alipay" or not re.fullmatch(r"https://qr\.alipay\.com/[!-~]{1,1024}", value):
        return False
    parsed = urlsplit(value)
    return bool(parsed.path.strip("/")) and "\\" not in value and "#" not in value


def _parse(data: object, *, merchant: str, number: str, amount: Decimal, method: str) -> QrResult:
    if not isinstance(data, dict) or str(data.get("code")) != "1":
        return QrResult(error="PAY-009")
    if isinstance(data.get("data"), dict):
        inner = data["data"]
        if "code" in inner and str(inner["code"]) != "1":
            return QrResult(error="PAY-009")
        for key in ("pid", "type", "out_trade_no", "trade_no", "money", "qrcode"):
            if key not in data or key not in inner or str(data[key]) == str(inner[key]):
                continue
            # 内外层金额必须是同一笔报出的同一个变动后应付金额。
            if key == "money":
                left = epay_service.valid_quoted_money(data[key], payable_for=amount)
                right = epay_service.valid_quoted_money(inner[key], payable_for=amount)
                if left is not None and left == right:
                    continue
            return QrResult(error="PAY-011", mismatch="conflict_" + key)
        data = {**data, **inner}
    provider = str(data.get("trade_no") or "").strip()
    for key, expected in (("pid", merchant), ("type", method), ("out_trade_no", number)):
        if str(data.get(key, expected)) != expected:
            return QrResult(error="PAY-011", mismatch=key)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", provider):
        return QrResult(error="PAY-011", mismatch="trade_no")
    price = epay_service.valid_quoted_money(data.get("money", amount), payable_for=amount)
    if price is None:
        raw = epay_service.exact_money(data.get("money", amount))
        return QrResult(error="PAY-011", mismatch="money", quoted_amount=raw, provider_no=provider)
    # 真实接口可同时返回 qrcode 和 urlscheme；不打开或编码普通网页、第三方图片。
    value = data.get("qrcode")
    if not _direct_qr(value, method):
        return QrResult(provider_no=provider, error="PAY-010")
    return QrResult(ciphertext=encrypt_text(value), provider_no=provider, quoted_amount=price)


async def _post(url: str, form: dict[str, str]) -> dict:
    async with httpx.AsyncClient(timeout=httpx.Timeout(6, connect=3), trust_env=False, follow_redirects=False) as client:
        async with client.stream("POST", url, data=form) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > 65536:
                    raise ValueError("支付响应过大")
    return json.loads(body)


async def request_code(
    gateway: PaymentGateway, number: str, amount: Decimal, notify_url: str, *, method: str,
) -> QrResult:
    """只发送一次；不跟随重定向，不记录请求体、签名、收款码和上游原文。"""
    if method not in ("alipay", "wxpay"):
        return QrResult(error="PAY-011", mismatch="type")
    merchant = gateway.merchant_id.strip()
    url = payment_gateway_service.resolve_mapi_url(gateway)
    fields = epay_service.generate_params({
        "pid": merchant, "type": method, "out_trade_no": number,
        "money": epay_service.format_money(amount), "name": f"账户充值 {amount:.2f}元",
        "notify_url": notify_url, "device": "pc",
    }, gateway.secret_key.strip())
    try:
        data = await asyncio.wait_for(_post(url, fields), timeout=7)
        return _parse(data, merchant=merchant, number=number, amount=amount, method=method)
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
        return QrResult(error="PAY-009")


def render_image(ciphertext: str | None, method: str) -> str | None:
    value = decrypt_text(ciphertext)
    if not _direct_qr(value, method):
        return None
    code = qrcode.QRCode(box_size=6, border=4)
    code.add_data(value)
    image = code.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
