"""Razorpay sandbox payment verification, test fixture signing, and webhook endpoints."""

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Order, Payment, User, UserRole
from app.schemas import (
    OrderDetailOut,
    TestPaymentFixtureSignRequest,
    TestPaymentFixtureSignResponse,
    VerifyRazorpayRequest,
)
from app.security import require_role
from app.services.orders import process_razorpay_webhook, verify_customer_payment
from app.services.razorpay_client import build_test_fixture_signature
from app.services.serializers import serialize_order

router = APIRouter(prefix="/api/v1/payments/razorpay", tags=["payments"])


@router.post("/verify", response_model=OrderDetailOut)
def verify_razorpay_payment(
    req: VerifyRazorpayRequest,
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Verify Razorpay payment signature/amount and atomically enqueue dispatch."""
    order = verify_customer_payment(db, customer=customer, req=req)
    return serialize_order(order, include_customer_otp=True, include_events=True)


@router.post("/test-fixture/sign", response_model=TestPaymentFixtureSignResponse)
def sign_test_fixture(
    req: TestPaymentFixtureSignRequest,
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> TestPaymentFixtureSignResponse:
    """Generate a signed test-fixture payment payload when live Razorpay sandbox keys are absent."""
    order = db.get(Order, req.order_id)
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.customer_id != customer.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not own this order")

    payment = db.scalar(select(Payment).where(Payment.order_id == order.id))
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment record not found")

    provider_payment_id = req.provider_payment_id or f"pay_fixture_{uuid.uuid4().hex[:14]}"
    try:
        signature = build_test_fixture_signature(
            provider_order_id=payment.provider_order_id,
            provider_payment_id=provider_payment_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    return TestPaymentFixtureSignResponse(
        order_id=order.id,
        razorpay_order_id=payment.provider_order_id,
        razorpay_payment_id=provider_payment_id,
        razorpay_signature=signature,
        amount_paise=payment.amount_paise,
    )


@router.post("/webhook")
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: str | None = Header(default=None, alias="X-Razorpay-Signature"),
    x_razorpay_event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id"),
    db: Session = Depends(get_db),
) -> dict:
    """Idempotent Razorpay webhook receiver verifying HMAC signature over raw body."""
    raw_body = await request.body()
    return process_razorpay_webhook(
        db,
        raw_body=raw_body,
        signature_header=x_razorpay_signature,
        event_id_header=x_razorpay_event_id,
    )
