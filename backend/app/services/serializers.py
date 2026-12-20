"""Shared ORM-to-Pydantic serialization enforcing role visibility boundaries."""

from __future__ import annotations

from decimal import Decimal

from app.config import get_settings
from app.models import (
    CourierOffer,
    CourierOfferStatus,
    Order,
    OrderStatus,
    Payment,
    Refund,
    ScannedDocument,
    Settlement,
    ShopPurchase,
)
from app.schemas import (
    OfferSummaryOut,
    OrderDetailOut,
    OrderEventOut,
    OrderItemOut,
    OtpSummaryOut,
    PaymentOut,
    PickupOut,
    RefundOut,
    ScannedDocumentOut,
    SettlementOut,
    ShopPurchaseOut,
    TrackingOut,
    UserSummary,
)
from app.security import decrypt_otp_for_customer


def serialize_user(user) -> UserSummary:
    return UserSummary(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        phone=getattr(user, "phone", None),
        role=user.role,
        is_available=user.is_available,
        account_status=getattr(user, "account_status", "ACTIVE"),
        phone_verified=bool(getattr(user, "phone_verified_at", None)),
        mfa_enabled=bool(getattr(user, "mfa_enabled", False)),
    )


def serialize_offer(offer: CourierOffer) -> OfferSummaryOut:
    return OfferSummaryOut(
        id=offer.id,
        order_id=offer.order_id,
        courier_id=offer.courier_id,
        courier_name=offer.courier.full_name if offer.courier else f"Courier #{offer.courier_id}",
        status=offer.status,
        offered_at=offer.offered_at,
        expires_at=offer.expires_at,
        responded_at=offer.responded_at,
        completed_at=offer.completed_at,
    )


def serialize_payment(payment: Payment) -> PaymentOut:
    settings = get_settings()
    return PaymentOut(
        id=payment.id, purchase_id=payment.purchase_id, customer_approved_at=payment.customer_approved_at,
        provider=payment.provider, provider_order_id=payment.provider_order_id, provider_payment_id=payment.provider_payment_id,
        amount_paise=payment.amount_paise, currency=payment.currency, status=payment.status,
        verification_mode=payment.verification_mode,
        key_id=settings.razorpay_key_id if payment.verification_mode == "razorpay_sandbox" else "rzp_test_fixture",
        last_error=payment.last_error, verified_at=payment.verified_at,
    )


def serialize_purchase(p: ShopPurchase, *, customer_safe: bool = False) -> ShopPurchaseOut:
    return ShopPurchaseOut(
        id=p.id,
        order_id=p.order_id,
        pickup_id=p.pickup_id,
        shop_id=p.shop_id,
        shop_name=p.shop.name if p.shop else f"Shop #{p.shop_id}",
        courier_id=p.courier_id,
        estimated_amount=Decimal(p.estimated_amount),
        actual_amount=Decimal(p.actual_amount) if p.actual_amount is not None else None,
        variance_amount=Decimal(p.variance_amount) if p.variance_amount is not None else None,
        payment_method=p.payment_method,
        receipt_number=p.receipt_number,
        status=p.status,
        notes=None if customer_safe else p.notes,
        purchased_at=p.purchased_at,
        supplemental_payment=serialize_payment(p.supplemental_payment) if p.supplemental_payment else None,
    )


def serialize_document(d: ScannedDocument, *, customer_safe: bool = False) -> ScannedDocumentOut:
    return ScannedDocumentOut(
        id=d.id,
        order_id=d.order_id,
        pickup_id=d.pickup_id,
        purchase_id=d.purchase_id,
        uploaded_by_user_id=d.uploaded_by_user_id,
        doc_type=d.doc_type,
        filename="Receipt summary" if customer_safe else d.filename,
        content_type=d.content_type,
        file_size=d.file_size,
        ocr_status=d.ocr_status,
        extracted_metadata={k: v for k, v in (d.extracted_metadata or {}).items() if k in {"detected_amount", "detected_receipt_no"}} if customer_safe else (d.extracted_metadata or {}),
        verified_by_admin_id=d.verified_by_admin_id,
        verified_at=d.verified_at,
        created_at=d.created_at,
    )


def serialize_refund(r: Refund) -> RefundOut:
    return RefundOut(
        id=r.id,
        order_id=r.order_id,
        payment_id=r.payment_id,
        requested_by_user_id=r.requested_by_user_id,
        approved_by_admin_id=r.approved_by_admin_id,
        refund_type=r.refund_type,
        reason=r.reason,
        amount_paise=r.amount_paise,
        status=r.status,
        provider_refund_id=r.provider_refund_id,
        processed_at=r.processed_at,
        created_at=r.created_at,
    )


def serialize_settlement(s: Settlement) -> SettlementOut:
    return SettlementOut(
        id=s.id,
        order_id=s.order_id,
        gross_customer_paise=s.gross_customer_paise,
        items_subtotal_paise=s.items_subtotal_paise,
        shop_actual_cost_paise=s.shop_actual_cost_paise,
        delivery_fee_paise=s.delivery_fee_paise,
        platform_fee_paise=s.platform_fee_paise,
        courier_payout_paise=s.courier_payout_paise,
        refunded_paise=s.refunded_paise,
        net_platform_paise=s.net_platform_paise,
        status=s.status,
        settled_at=s.settled_at,
        created_at=s.created_at,
    )


def serialize_order(
    order: Order,
    *,
    include_customer_otp: bool = False,
    include_events: bool = False,
) -> OrderDetailOut:
    settings = get_settings()

    pickups_out: list[PickupOut] = []
    for pickup in order.pickups:
        items_out: list[OrderItemOut] = []
        for item in pickup.items:
            inv = item.inventory
            prod = inv.product
            line_total = (Decimal(item.unit_price_at_checkout) * item.quantity).quantize(Decimal("0.01"))
            items_out.append(
                OrderItemOut(
                    id=item.id,
                    inventory_id=item.inventory_id,
                    sku=prod.sku,
                    product_name=prod.name,
                    unit=prod.unit,
                    quantity=item.quantity,
                    unit_price_at_checkout=Decimal(item.unit_price_at_checkout),
                    line_total=line_total,
                    is_picked=bool(item.is_picked),
                    picked_at=item.picked_at,
                )
            )
        pickups_out.append(
            PickupOut(
                id=pickup.id,
                shop_id=pickup.shop_id,
                shop_name=pickup.shop.name,
                shop_address=pickup.shop.address,
                shop_lat=pickup.shop.lat,
                shop_lng=pickup.shop.lng,
                status=pickup.status,
                picked_up_at=pickup.picked_up_at,
                arrived_at=pickup.arrived_at,
                items=items_out,
                purchase=serialize_purchase(pickup.purchase, customer_safe=include_customer_otp) if pickup.purchase else None,
            )
        )

    payment_out = serialize_payment(order.payment) if order.payment else None

    tracking_active = order.status in {
        OrderStatus.COURIER_ACCEPTED,
        OrderStatus.OUT_FOR_DELIVERY,
    }
    tracking_out = TrackingOut(
        active=tracking_active,
        last_lat=order.last_lat,
        last_lng=order.last_lng,
        last_location_at=order.last_location_at,
        last_location_seq=order.last_location_seq,
        courier_id=order.courier_id,
        courier_name=order.courier.full_name if order.courier else None,
    )

    active_offer = None
    for offer in reversed(order.offers):
        if offer.status in {CourierOfferStatus.PENDING, CourierOfferStatus.ACCEPTED, CourierOfferStatus.COMPLETED}:
            active_offer = serialize_offer(offer)
            break

    otp_rec = order.delivery_otp
    if otp_rec is None:
        otp_out = OtpSummaryOut(
            issued=False,
            verified=False,
            consumed=False,
            failed_attempts=0,
            max_attempts=settings.otp_max_attempts,
        )
    else:
        customer_code = None
        if (
            include_customer_otp
            and otp_rec.consumed_at is None
            and order.status == OrderStatus.OUT_FOR_DELIVERY
            and (order.pricing_mode != "AFTER_COLLECTION" or (order.payment and order.payment.status == "VERIFIED"))
        ):
            customer_code = decrypt_otp_for_customer(order.id, otp_rec.code_encrypted)
        otp_out = OtpSummaryOut(
            issued=True,
            verified=otp_rec.verified_at is not None,
            consumed=otp_rec.consumed_at is not None,
            failed_attempts=otp_rec.failed_attempts,
            max_attempts=otp_rec.max_attempts,
            expires_at=otp_rec.expires_at,
            verified_at=otp_rec.verified_at,
            consumed_at=otp_rec.consumed_at,
            customer_code=customer_code,
        )

    events_out: list[OrderEventOut] = []
    if include_events:
        events_out = [
            OrderEventOut(
                id=e.id,
                event_type=e.event_type,
                detail=e.detail,
                actor_user_id=e.actor_user_id,
                created_at=e.created_at,
            )
            for e in order.events
        ]

    return OrderDetailOut(
        pricing_mode=order.pricing_mode,
        estimated_total=order.estimated_total,
        price_finalized_at=order.price_finalized_at,
        id=order.id,
        customer_id=order.customer_id,
        customer_name=order.customer.full_name,
        courier_id=order.courier_id,
        courier_name=order.courier.full_name if order.courier else None,
        status=order.status,
        status_label=OrderStatus.label(order.status),
        items_subtotal=Decimal(order.items_subtotal),
        delivery_fee=Decimal(order.delivery_fee),
        platform_fee=Decimal(order.platform_fee),
        tax_amount=Decimal(order.tax_amount),
        discount_amount=Decimal(order.discount_amount),
        total_amount=Decimal(order.total_amount),
        delivery_pin=order.delivery_pin,
        delivery_address=order.delivery_address,
        delivery_lat=order.delivery_lat,
        delivery_lng=order.delivery_lng,
        created_at=order.created_at,
        paid_at=order.paid_at,
        accepted_at=order.accepted_at,
        cancelled_at=order.cancelled_at,
        cancellation_reason=order.cancellation_reason,
        delivered_at=order.delivered_at,
        pickups=pickups_out,
        payment=payment_out,
        refunds=[serialize_refund(r) for r in order.refunds],
        settlement=serialize_settlement(order.settlement) if order.settlement else None,
        documents=[serialize_document(d, customer_safe=include_customer_otp) for d in order.documents if not include_customer_otp or d.doc_type == "SHOP_RECEIPT"],
        tracking=tracking_out,
        active_offer=active_offer,
        otp=otp_out,
        dispatch_status=order.dispatch_job.status if order.dispatch_job else None,
        dispatch_attempts=order.dispatch_job.attempt_count if order.dispatch_job else 0,
        events=events_out,
    )
