"""Razorpay sandbox order creation, signature verification, and payment lookup."""

from __future__ import annotations

from dataclasses import dataclass
import uuid

import httpx

from app.config import get_settings
from app.security import razorpay_payment_signature, verify_razorpay_payment_signature


@dataclass(frozen=True)
class RazorpayOrderCreated:
    provider_order_id: str
    verification_mode: str
    key_id: str


def get_active_razorpay_secret() -> str:
    """Return configured Razorpay key secret, or deterministic local fixture secret when enabled."""
    settings = get_settings()
    if settings.razorpay_live_sandbox_enabled:
        return settings.razorpay_key_secret
    if settings.allow_test_payment_fixtures:
        return settings.razorpay_webhook_secret or "dev-razorpay-fixture-secret"
    raise RuntimeError("Razorpay credentials are not configured and test fixtures are disabled")


def create_provider_order(*, receipt: str, amount_paise: int, currency: str = "INR") -> RazorpayOrderCreated:
    """Create a Razorpay sandbox order when credentials exist, else a controlled fixture order."""
    settings = get_settings()
    if settings.razorpay_live_sandbox_enabled:
        response = httpx.post(
            "https://api.razorpay.com/v1/orders",
            auth=(settings.razorpay_key_id, settings.razorpay_key_secret),
            json={
                "amount": amount_paise,
                "currency": currency,
                "receipt": receipt,
                "payment_capture": 1,
            },
            timeout=10.0,
        )
        response.raise_for_status()
        payload = response.json()
        return RazorpayOrderCreated(
            provider_order_id=payload["id"],
            verification_mode="razorpay_sandbox",
            key_id=settings.razorpay_key_id,
        )

    if not settings.allow_test_payment_fixtures:
        raise RuntimeError("Razorpay sandbox credentials are missing")

    return RazorpayOrderCreated(
        provider_order_id=f"order_fixture_{uuid.uuid4().hex[:14]}",
        verification_mode="test_fixture",
        key_id="rzp_test_fixture",
    )


def verify_client_payment_signature(
    *,
    provider_order_id: str,
    provider_payment_id: str,
    signature: str,
) -> bool:
    """Verify Razorpay checkout HMAC-SHA256 signature."""
    secret = get_active_razorpay_secret()
    return verify_razorpay_payment_signature(
        provider_order_id=provider_order_id,
        provider_payment_id=provider_payment_id,
        provided_signature=signature,
        secret=secret,
    )


def build_test_fixture_signature(*, provider_order_id: str, provider_payment_id: str) -> str:
    """Generate a valid Razorpay HMAC-SHA256 signature when test fixtures are enabled."""
    settings = get_settings()
    if settings.razorpay_live_sandbox_enabled or not settings.allow_test_payment_fixtures:
        raise PermissionError("Test payment fixtures are disabled when live keys are set or fixtures off")
    return razorpay_payment_signature(
        order_id=provider_order_id,
        payment_id=provider_payment_id,
        secret=get_active_razorpay_secret(),
    )


def fetch_razorpay_payment_status(provider_payment_id: str) -> dict | None:
    """Fetch authoritative payment status from Razorpay API when live sandbox keys are active."""
    settings = get_settings()
    if not settings.razorpay_live_sandbox_enabled:
        return None
    response = httpx.get(
        f"https://api.razorpay.com/v1/payments/{provider_payment_id}",
        auth=(settings.razorpay_key_id, settings.razorpay_key_secret),
        timeout=10.0,
    )
    response.raise_for_status()
    return response.json()
