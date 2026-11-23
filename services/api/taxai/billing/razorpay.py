"""Razorpay adapter: orders API, checkout signature and webhook signature verification.

Mode `fake` (default) creates orders locally and never calls the network; signatures are still real
HMAC-SHA256 checks using the configured (or default test) secrets. Mode `live` calls api.razorpay.com.
Env: TAXAI_RAZORPAY_MODE, TAXAI_RAZORPAY_KEY_ID, TAXAI_RAZORPAY_KEY_SECRET, TAXAI_RAZORPAY_WEBHOOK_SECRET.
"""
import hashlib
import hmac
import uuid

import httpx
from pydantic_settings import BaseSettings, SettingsConfigDict


class RazorpaySettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TAXAI_RAZORPAY_", env_file=".env", extra="ignore")
    mode: str = "fake"
    key_id: str = "rzp_test_fake_key"
    key_secret: str = "rzp_test_fake_secret"
    webhook_secret: str = "rzp_test_fake_webhook_secret"
    api_url: str = "https://api.razorpay.com/v1"


class RazorpayError(Exception):
    pass


def _sig(secret: str, msg: bytes) -> str:
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


class Razorpay:
    def __init__(self, s: RazorpaySettings | None = None, transport: httpx.BaseTransport | None = None):
        self.s = s or RazorpaySettings()
        self.transport = transport
        if self.s.mode == "live" and (self.s.key_id.startswith("rzp_test_fake") or self.s.key_secret.startswith("rzp_test_fake")):
            raise RazorpayError("Razorpay live mode needs TAXAI_RAZORPAY_KEY_ID / KEY_SECRET")

    @property
    def key_id(self) -> str:
        return self.s.key_id

    def create_order(self, amount_paise: int, receipt: str, notes: dict) -> dict:
        if amount_paise <= 0:
            raise RazorpayError("amount must be positive")
        body = {"amount": amount_paise, "currency": "INR", "receipt": receipt[:40], "notes": notes}
        if self.s.mode != "live":
            return {"id": f"order_fake{uuid.uuid4().hex[:14]}", "entity": "order", "status": "created", **body}
        try:
            with httpx.Client(transport=self.transport, timeout=20) as h:
                r = h.post(f"{self.s.api_url}/orders", json=body, auth=(self.s.key_id, self.s.key_secret))
        except httpx.HTTPError as e:
            raise RazorpayError(f"razorpay: {e}")
        if r.status_code >= 300:
            raise RazorpayError(f"razorpay HTTP {r.status_code}: {r.text[:200]}")
        return r.json()

    def checkout_signature(self, order_id: str, payment_id: str) -> str:
        return _sig(self.s.key_secret, f"{order_id}|{payment_id}".encode())

    def verify_payment(self, order_id: str, payment_id: str, signature: str) -> bool:
        return hmac.compare_digest(self.checkout_signature(order_id, payment_id), signature or "")

    def webhook_signature(self, raw_body: bytes) -> str:
        return _sig(self.s.webhook_secret, raw_body)

    def verify_webhook(self, raw_body: bytes, signature: str | None) -> bool:
        return hmac.compare_digest(self.webhook_signature(raw_body), signature or "")
