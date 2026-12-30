"""易支付支付宝站内取码。只有经核实的支付宝 HTTPS 直达码可用于展示。"""

import asyncio
import base64
import io
import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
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


def _direct_qr(value: object) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"https://qr\.alipay\.com/[!-~]{1,1024}", value):
        return False
    parsed = urlsplit(value)
    return bool(parsed.path.strip("/")) and "\\" not in value and not parsed.fragment


def _parse(data: object, *, merchant: str, number: str, amount: Decimal) -> QrResult:
    if not isinstance(data, dict) or str(data.get("code")) != "1":
        return QrResult(error="PAY-009")
    if isinstance(data.get("data"), dict):
        inner = data["data"]
        if "code" in inner and str(inner["code"]) != "1":
            return QrResult(error="PAY-009")
        for field_name in ("pid", "type", "out_trade_no", "trade_no", "money", "qrcode"):
            if field_name in data and field_name in inner and str(data[field_name]) != str(inner[field_name]):
                return QrResult(error="PAY-011")
        data = {**data, **inner}
    provider = str(data.get("trade_no") or "").strip()
    try:
        if (
            str(data.get("pid", merchant)) != merchant or data.get("type", "alipay") != "alipay"
            or data.get("out_trade_no", number) != number
            or Decimal(str(data.get("money", amount))) != amount
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", provider)
        ):
            return QrResult(error="PAY-011")
    except InvalidOperation:
        return QrResult(error="PAY-011")
    # 真实接口可同时返回 qrcode 和 urlscheme；不打开或编码普通网页、第三方图片。
    value = data.get("qrcode")
    if not _direct_qr(value):
        return QrResult(provider_no=provider, error="PAY-010")
    return QrResult(ciphertext=encrypt_text(value), provider_no=provider)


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


async def request_code(gateway: PaymentGateway, number: str, amount: Decimal, notify_url: str) -> QrResult:
    """只发送一次；不跟随重定向，不记录请求体、签名、收款码和上游原文。"""
    merchant = gateway.merchant_id.strip()
    url = payment_gateway_service.resolve_mapi_url(gateway)
    fields = epay_service.generate_params({
        "pid": merchant, "type": "alipay", "out_trade_no": number,
        "money": epay_service.format_money(amount), "name": f"账户充值 {amount:.2f}元",
        "notify_url": notify_url, "device": "pc",
    }, gateway.secret_key.strip())
    try:
        data = await asyncio.wait_for(_post(url, fields), timeout=7)
        return _parse(data, merchant=merchant, number=number, amount=amount)
    except (httpx.HTTPError, ValueError, asyncio.TimeoutError):
        return QrResult(error="PAY-009")


def render_image(ciphertext: str | None) -> str | None:
    value = decrypt_text(ciphertext)
    if not _direct_qr(value):
        return None
    code = qrcode.QRCode(box_size=6, border=4)
    code.add_data(value)
    image = code.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
