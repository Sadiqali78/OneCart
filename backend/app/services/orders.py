"""Order checkout, Razorpay payment verification, pickup confirmation, OTP, and delivery services."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
import hashlib
import json
import os

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.models import (
    Cart,
    CartItem,
    CourierOffer,
    CourierOfferStatus,
    DeliveryOtp,
    DispatchJob,
    DispatchJobStatus,
    Order,
    OrderItem,
    OrderStatus,
    Payment,
    PaymentEvent,
    PaymentStatus,
    Pickup,
    PickupStatus,
    PurchaseStatus,
    ScannedDocument,
    ShopInventory,
    ShopPurchase,
    User,
    utcnow,
)
from app.schemas import (
    CheckoutItemIn,
    CheckoutRequest,
    QuoteResponse,
    QuoteShopBreakdown,
    RecordPurchaseRequest,
    VerifyRazorpayRequest,
)
from app.security import (
    encrypt_otp_for_customer,
    generate_otp_code,
    hash_otp_code,
    verify_otp_digest,
    verify_razorpay_webhook_signature,
)
from app.services.discovery import ensure_orderable, validate_destination
from app.services.notifications import create_notification, record_order_event
from app.services.pricing import compute_pricing_breakdown
from app.services.razorpay_client import (
    create_provider_order,
    fetch_razorpay_payment_status,
    verify_client_payment_signature,
)
from app.services.reporting import upsert_order_settlement
from app.services.wallet import credit


def _load_order_full(db: Session, order_id: int) -> Order | None:
    stmt = (
        select(Order)
        .where(Order.id == order_id)
        .options(
            joinedload(Order.customer),
            joinedload(Order.courier),
            joinedload(Order.payment),
            joinedload(Order.refunds),
            joinedload(Order.settlement),
            joinedload(Order.documents),
            joinedload(Order.dispatch_job),
            joinedload(Order.delivery_otp),
            joinedload(Order.offers).joinedload(CourierOffer.courier),
            joinedload(Order.events),
            joinedload(Order.pickups).joinedload(Pickup.shop),
            joinedload(Order.pickups).joinedload(Pickup.purchase).joinedload(ShopPurchase.shop),
            joinedload(Order.pickups)
            .joinedload(Pickup.items)
            .joinedload(OrderItem.inventory)
            .joinedload(ShopInventory.product),
        )
    )
    return db.execute(stmt).unique().scalar_one_or_none()


def get_order_for_view(db: Session, order_id: int) -> Order:
    order = _load_order_full(db, order_id)
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    return order


def _aggregate_items(items: list[CheckoutItemIn]) -> dict[int, int]:
    aggregated: dict[int, int] = defaultdict(int)
    for item in items:
        aggregated[item.inventory_id] += item.quantity
    return dict(aggregated)


def _fingerprint_checkout(req: CheckoutRequest, qty_by_inv: dict[int, int]) -> str:
    canonical = {
        "items": sorted([{"inventory_id": k, "quantity": v} for k, v in qty_by_inv.items()], key=lambda x: x["inventory_id"]),
        "delivery_pin": req.delivery_pin.strip(),
        "delivery_address": req.delivery_address.strip(),
        "pricing_mode": req.pricing_mode,
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode("utf-8")).hexdigest()


def calculate_quote(db: Session, items: list[CheckoutItemIn]) -> QuoteResponse:
    """Validate item selection and compute server-authoritative totals."""
    qty_by_inv = _aggregate_items(items)
    if not qty_by_inv:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one item is required")

    inventories = list(
        db.execute(
            select(ShopInventory)
            .where(ShopInventory.id.in_(sorted(qty_by_inv.keys())))
            .options(joinedload(ShopInventory.shop), joinedload(ShopInventory.product))
        )
        .scalars()
        .all()
    )
    inv_map = {inv.id: inv for inv in inventories}
    if len(inv_map) != len(qty_by_inv):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One or more catalog items were not found")

    by_shop: dict[int, list[tuple[ShopInventory, int]]] = defaultdict(list)
    for inv_id, qty in qty_by_inv.items():
        inv = inv_map[inv_id]
        ensure_orderable(inv)
        available = inv.on_hand_qty - inv.reserved_qty
        if available < qty:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient stock for {inv.product.name} at {inv.shop.name}",
            )
        by_shop[inv.shop_id].append((inv, qty))


    total = Decimal("0.00")
    shop_breakdowns: list[QuoteShopBreakdown] = []
    for shop_id in sorted(by_shop.keys()):
        entries = by_shop[shop_id]
        shop = entries[0][0].shop
        subtotal = Decimal("0.00")
        lines = []
        for inv, qty in entries:
            line_total = (Decimal(inv.unit_price) * qty).quantize(Decimal("0.01"))
            subtotal += line_total
            lines.append(
                {
                    "inventory_id": inv.id,
                    "product_name": inv.product.name,
                    "unit": inv.product.unit,
                    "quantity": qty,
                    "unit_price": str(Decimal(inv.unit_price).quantize(Decimal("0.01"))),
                    "line_total": str(line_total),
                }
            )
        total += subtotal
        shop_breakdowns.append(
            QuoteShopBreakdown(
                shop_id=shop.id,
                shop_name=shop.name,
                shop_address=shop.address,
                subtotal=subtotal.quantize(Decimal("0.01")),
                items=lines,
            )
        )

    pricing = compute_pricing_breakdown(db, items_subtotal=total, shop_count=len(shop_breakdowns))
    return QuoteResponse(
        shop_count=len(shop_breakdowns),
        items_subtotal=pricing.items_subtotal,
        delivery_fee=pricing.delivery_fee,
        platform_fee=pricing.platform_fee,
        tax_amount=pricing.tax_amount,
        discount_amount=pricing.discount_amount,
        total_amount=pricing.total_amount,
        shops=shop_breakdowns,
    )


def place_checkout_order(
    db: Session,
    *,
    customer: User,
    req: CheckoutRequest,
    idempotency_key: str | None,
) -> tuple[Order, bool]:
    """Create one order with distinct shop pickups idempotently in a single DB transaction."""
    effective_key = (idempotency_key or req.idempotency_key or "").strip() or None
    qty_by_inv = _aggregate_items(req.items)
    fingerprint = _fingerprint_checkout(req, qty_by_inv)

    # Serialize concurrent checkout retries for this customer.
    db.scalar(select(User.id).where(User.id == customer.id).with_for_update())
    if effective_key is not None:
        existing = db.scalar(
            select(Order).where(
                Order.customer_id == customer.id,
                Order.idempotency_key == effective_key,
            )
        )
        if existing is not None:
            if (existing.request_fingerprint and existing.request_fingerprint != fingerprint) or (existing.delivery_lat, existing.delivery_lng) != (req.delivery_lat, req.delivery_lng):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency-Key was already used for a different cart or delivery pin",
                )
            return get_order_for_view(db, existing.id), False

    delivery_city = validate_destination(req.delivery_pin, req.delivery_lat, req.delivery_lng)
    # Lock inventory rows in deterministic order to avoid deadlocks.
    locked_inventories = list(
        db.execute(
            select(ShopInventory)
            .where(ShopInventory.id.in_(sorted(qty_by_inv.keys())))
            .order_by(ShopInventory.id.asc())
            .with_for_update()
        )
        .scalars()
        .all()
    )
    inv_map = {inv.id: inv for inv in locked_inventories}
    if len(inv_map) != len(qty_by_inv):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="One or more catalog items were not found")

    by_shop: dict[int, list[tuple[ShopInventory, int]]] = defaultdict(list)
    total_amount = Decimal("0.00")
    for inv_id in sorted(qty_by_inv.keys()):
        inv = inv_map[inv_id]
        ensure_orderable(inv)
        if inv.shop.city != delivery_city:
            raise HTTPException(400, "Pickup and delivery locations must be within the same supported city")
        qty = qty_by_inv[inv_id]
        if inv.on_hand_qty - inv.reserved_qty < qty:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient stock for inventory #{inv.id}",
            )
        inv.reserved_qty += qty
        by_shop[inv.shop_id].append((inv, qty))
        total_amount += (Decimal(inv.unit_price) * qty).quantize(Decimal("0.01"))


    pricing = compute_pricing_breakdown(db, items_subtotal=total_amount, shop_count=len(by_shop))
    if req.expected_total is not None:
        expected_q = Decimal(req.expected_total).quantize(Decimal("0.01"))
        if pricing.total_amount != expected_q:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Order total changed from INR {expected_q} to INR {pricing.total_amount}. "
                    "Please review the updated quote and confirm before placing your order."
                ),
            )

    order = Order(
        customer_id=customer.id,
        idempotency_key=effective_key,
        request_fingerprint=fingerprint,
        status=OrderStatus.FINDING_COURIER if req.pricing_mode == "AFTER_COLLECTION" else OrderStatus.PAYMENT_PENDING,
        pricing_mode=req.pricing_mode,
        estimated_total=pricing.total_amount,
        items_subtotal=pricing.items_subtotal,
        delivery_fee=pricing.delivery_fee,
        platform_fee=pricing.platform_fee,
        tax_amount=pricing.tax_amount,
        discount_amount=pricing.discount_amount,
        total_amount=pricing.total_amount,
        delivery_pin=req.delivery_pin.strip(),
        delivery_address=req.delivery_address.strip(),
        delivery_lat=req.delivery_lat,
        delivery_lng=req.delivery_lng,
    )
    db.add(order)
    db.flush()

    for shop_id in sorted(by_shop.keys()):
        pickup = Pickup(
            order_id=order.id,
            shop_id=shop_id,
            status=PickupStatus.PENDING,
        )
        db.add(pickup)
        db.flush()
        shop_est = Decimal("0.00")
        for inv, qty in by_shop[shop_id]:
            line_price = Decimal(inv.unit_price).quantize(Decimal("0.01"))
            shop_est += (line_price * qty).quantize(Decimal("0.01"))
            db.add(
                OrderItem(
                    pickup_id=pickup.id,
                    inventory_id=inv.id,
                    quantity=qty,
                    unit_price_at_checkout=line_price,
                )
            )
        db.add(
            ShopPurchase(
                order_id=order.id,
                pickup_id=pickup.id,
                shop_id=shop_id,
                estimated_amount=shop_est.quantize(Decimal("0.01")),
                status=PurchaseStatus.PENDING,
            )
        )

    # Clear customer persistent cart after order creation.
    cart = db.scalar(select(Cart).where(Cart.customer_id == customer.id))
    if cart is not None:
        for c_item in list(
            db.execute(select(CartItem).where(CartItem.cart_id == cart.id)).scalars().all()
        ):
            db.delete(c_item)

    if req.pricing_mode == "AFTER_COLLECTION":
        db.add(DispatchJob(order_id=order.id, status=DispatchJobStatus.QUEUED, attempt_count=0, next_run_at=utcnow()))
        record_order_event(db, order_id=order.id, actor_user_id=customer.id, event_type="ORDER_CREATED",
                           detail=f"Order placed. Estimate INR {order.total_amount}; final bill follows receipt-backed collection.")
        create_notification(db, user_id=customer.id, order_id=order.id, event_type="ORDER_CONFIRMED",
                            dedup_key=f"order_confirmed:{order.id}", title="Order placed",
                            body="Finding your courier. Pay the final bill after all products are collected.")
        db.commit()
        return get_order_for_view(db, order.id), True

    amount_paise = int((pricing.total_amount * 100).quantize(Decimal("1")))
    provider_order = create_provider_order(
        receipt=f"onecart_order_{order.id}",
        amount_paise=amount_paise,
        currency="INR",
    )
    payment = Payment(
        order_id=order.id,
        provider="razorpay",
        provider_order_id=provider_order.provider_order_id,
        amount_paise=amount_paise,
        currency="INR",
        status=PaymentStatus.PENDING,
        verification_mode=provider_order.verification_mode,
    )
    db.add(payment)
    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=customer.id,
        event_type="ORDER_CREATED",
        detail=f"Order created with {len(by_shop)} shop pickup(s) (INR {order.total_amount}); payment pending.",
    )
    db.commit()
    return get_order_for_view(db, order.id), True


def _finalize_verified_payment(
    db: Session,
    *,
    payment: Payment,
    provider_payment_id: str,
    source: str,
    actor_user_id: int | None = None,
) -> Order:
    """Persist verified payment and enqueue exactly one dispatch job in the same DB transaction."""
    order = db.scalar(select(Order).where(Order.id == payment.order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

    if payment.status == PaymentStatus.VERIFIED:
        return get_order_for_view(db, order.id)

    collected_payment = (order.pricing_mode == "AFTER_COLLECTION" and order.price_finalized_at is not None
                         and order.status == OrderStatus.OUT_FOR_DELIVERY)
    if order.status != OrderStatus.PAYMENT_PENDING and not collected_payment:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Order #{order.id} is in state {order.status}, cannot verify payment",
        )

    now = utcnow()
    payment.status = PaymentStatus.VERIFIED
    payment.provider_payment_id = provider_payment_id
    payment.verified_at = now
    payment.last_error = None

    if not collected_payment:
        order.status = OrderStatus.FINDING_COURIER
    order.paid_at = now
    if collected_payment and order.delivery_otp:
        order.delivery_otp.expires_at = now + timedelta(seconds=get_settings().otp_ttl_seconds)

    existing_job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == order.id))
    if existing_job is None and not collected_payment:
        db.add(
            DispatchJob(
                order_id=order.id,
                status=DispatchJobStatus.QUEUED,
                attempt_count=0,
                next_run_at=now,
            )
        )

    upsert_order_settlement(db, order=order, refunded_paise=0)

    create_notification(
        db,
        user_id=order.customer_id,
        order_id=order.id,
        event_type="ORDER_CONFIRMED",
        dedup_key=f"payment_confirmed:{order.id}",
        title=f"Order #{order.id} payment received",
        body="Final bill paid. Your courier is on the way." if collected_payment else "Payment verified. Finding a courier for your order.",
    )
    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=actor_user_id,
        event_type="PAYMENT_VERIFIED",
        detail=f"Payment verified via {source}." + (" Final bill paid." if collected_payment else " Dispatch queued."),
    )
    db.commit()
    return get_order_for_view(db, order.id)


def verify_customer_payment(
    db: Session,
    *,
    customer: User,
    req: VerifyRazorpayRequest,
) -> Order:
    """Verify Razorpay client payment signature, amount, and order match."""
    payment = db.scalar(select(Payment).where(Payment.order_id == req.order_id).with_for_update())
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment record not found")

    order = db.scalar(select(Order).where(Order.id == req.order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.customer_id != customer.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not own this order")

    if payment.status == PaymentStatus.VERIFIED:
        return get_order_for_view(db, order.id)

    if payment.provider_order_id != req.razorpay_order_id:
        payment.last_error = "Razorpay order_id mismatch"
        record_order_event(
            db,
            order_id=order.id,
            actor_user_id=customer.id,
            event_type="PAYMENT_MISMATCH",
            detail=f"Mismatched razorpay_order_id {req.razorpay_order_id}",
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Razorpay order_id does not match this order")

    if not verify_client_payment_signature(
        provider_order_id=req.razorpay_order_id,
        provider_payment_id=req.razorpay_payment_id,
        signature=req.razorpay_signature,
    ):
        payment.last_error = "Invalid Razorpay signature"
        record_order_event(
            db,
            order_id=order.id,
            actor_user_id=customer.id,
            event_type="PAYMENT_SIGNATURE_FAILED",
            detail="Invalid Razorpay payment signature; order kept pending.",
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Razorpay payment signature")

    settings = get_settings()
    if settings.razorpay_live_sandbox_enabled:
        remote = fetch_razorpay_payment_status(req.razorpay_payment_id)
        if remote is None or remote.get("order_id") != payment.provider_order_id:
            payment.last_error = "Gateway order mismatch"
            db.commit()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Gateway payment order mismatch")
        if int(remote.get("amount", -1)) != payment.amount_paise or remote.get("currency") != payment.currency:
            payment.last_error = "Gateway amount mismatch"
            db.commit()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Gateway payment amount mismatch")
        if remote.get("status") != "captured":
            payment.last_error = f"Gateway status '{remote.get('status')}' awaiting reconciliation"
            record_order_event(
                db,
                order_id=order.id,
                actor_user_id=customer.id,
                event_type="PAYMENT_UNCERTAIN",
                detail=payment.last_error,
            )
            db.commit()
            return get_order_for_view(db, order.id)
    elif req.simulated_outcome == "uncertain":
        payment.provider_payment_id = req.razorpay_payment_id
        payment.last_error = "Uncertain payment status; pending reconciliation"
        record_order_event(
            db,
            order_id=order.id,
            actor_user_id=customer.id,
            event_type="PAYMENT_UNCERTAIN",
            detail="Payment returned uncertain state; kept in Payment Pending for reconciliation.",
        )
        db.commit()
        return get_order_for_view(db, order.id)

    return _finalize_verified_payment(
        db,
        payment=payment,
        provider_payment_id=req.razorpay_payment_id,
        source="client_verify",
        actor_user_id=customer.id,
    )


def process_razorpay_webhook(
    db: Session,
    *,
    raw_body: bytes,
    signature_header: str | None,
    event_id_header: str | None,
) -> dict:
    """Verify Razorpay webhook signature, deduplicate event_id, and match order & amount."""
    settings = get_settings()
    if not signature_header or not verify_razorpay_webhook_signature(
        raw_body, signature_header, settings.razorpay_webhook_secret
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook signature")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload") from exc

    event_type = payload.get("event", "")
    payment_entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
    provider_order_id = payment_entity.get("order_id")
    provider_payment_id = payment_entity.get("id")
    entity_status = payment_entity.get("status")

    event_id = (event_id_header or "").strip()
    if not event_id:
        digest = hashlib.sha256(raw_body).hexdigest()[:24]
        event_id = f"{event_type}:{provider_payment_id or 'none'}:{digest}"

    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:event_id))"), {"event_id": event_id})
    existing_evt = db.scalar(select(PaymentEvent).where(PaymentEvent.event_id == event_id))
    if existing_evt is not None:
        return {"status": "duplicate_ignored", "event_id": event_id}

    if not provider_order_id:
        db.add(
            PaymentEvent(
                event_id=event_id,
                event_type=event_type,
                provider_order_id=None,
                provider_payment_id=provider_payment_id,
                processing_status="ignored_no_order_id",
                payload=payload,
            )
        )
        db.commit()
        return {"status": "ignored_no_order_id", "event_id": event_id}

    payment = db.scalar(
        select(Payment).where(Payment.provider_order_id == provider_order_id).with_for_update()
    )
    if payment is None:
        db.add(
            PaymentEvent(
                event_id=event_id,
                event_type=event_type,
                provider_order_id=provider_order_id,
                provider_payment_id=provider_payment_id,
                processing_status="unknown_order",
                payload=payload,
            )
        )
        db.commit()
        return {"status": "unknown_order", "event_id": event_id}

    entity_amount = payment_entity.get("amount")
    entity_currency = payment_entity.get("currency", "INR")
    if entity_amount is not None and (int(entity_amount) != payment.amount_paise or entity_currency != payment.currency):
        payment.last_error = f"Webhook amount/currency mismatch ({entity_amount} {entity_currency})"
        db.add(
            PaymentEvent(
                event_id=event_id,
                event_type=event_type,
                provider_order_id=provider_order_id,
                provider_payment_id=provider_payment_id,
                processing_status="amount_mismatch",
                payload=payload,
            )
        )
        record_order_event(
            db,
            order_id=payment.order_id,
            event_type="PAYMENT_MISMATCH",
            detail=payment.last_error,
        )
        db.commit()
        return {"status": "amount_mismatch", "event_id": event_id}

    is_captured = event_type in {"payment.captured", "order.paid"} and (
        entity_status in {None, "captured", "paid"}
    )
    if is_captured and provider_payment_id:
        db.add(
            PaymentEvent(
                event_id=event_id,
                event_type=event_type,
                provider_order_id=provider_order_id,
                provider_payment_id=provider_payment_id,
                processing_status="processed",
                payload=payload,
            )
        )
        _finalize_verified_payment(
            db,
            payment=payment,
            provider_payment_id=provider_payment_id,
            source="razorpay_webhook",
        )
        return {"status": "processed", "event_id": event_id, "order_id": payment.order_id}

    payment.last_error = f"Webhook event {event_type} ({entity_status}) kept pending for reconciliation"
    db.add(
        PaymentEvent(
            event_id=event_id,
            event_type=event_type,
            provider_order_id=provider_order_id,
            provider_payment_id=provider_payment_id,
            processing_status="pending_reconciliation",
            payload=payload,
        )
    )
    record_order_event(
        db,
        order_id=payment.order_id,
        event_type="PAYMENT_UNCERTAIN",
        detail=payment.last_error,
    )
    db.commit()
    return {"status": "pending_reconciliation", "event_id": event_id, "order_id": payment.order_id}


def reconcile_pending_payment(
    db: Session,
    *,
    admin: User,
    order_id: int,
    provider_payment_id: str | None,
    confirm_captured: bool,
) -> Order:
    """Admin reconciliation of an uncertain or pending payment."""
    payment = db.scalar(select(Payment).where(Payment.order_id == order_id).with_for_update())
    if payment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment record not found")

    if payment.status == PaymentStatus.VERIFIED:
        return get_order_for_view(db, order_id)

    if not confirm_captured:
        payment.last_error = "Reconciliation checked: still awaiting capture"
        record_order_event(
            db,
            order_id=order_id,
            actor_user_id=admin.id,
            event_type="PAYMENT_RECONCILE_PENDING",
            detail=payment.last_error,
        )
        db.commit()
        return get_order_for_view(db, order_id)

    resolved_payment_id = provider_payment_id or payment.provider_payment_id or f"pay_reconciled_{order_id}"
    return _finalize_verified_payment(
        db,
        payment=payment,
        provider_payment_id=resolved_payment_id,
        source="admin_reconciliation",
        actor_user_id=admin.id,
    )


def arrive_at_shop(db: Session, *, courier: User, order_id: int, pickup_id: int) -> Order:
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(404, "Order not found")
    if order.courier_id != courier.id:
        raise HTTPException(403, "You are not the assigned courier")
    if order.status != OrderStatus.COURIER_ACCEPTED:
        raise HTTPException(409, "Order is not in the pickup phase")
    pickup = db.scalar(select(Pickup).where(Pickup.id == pickup_id, Pickup.order_id == order.id).with_for_update())
    if pickup is None:
        raise HTTPException(404, "Pickup not found")
    if pickup.arrived_at is None:
        pickup.arrived_at = utcnow()
        pickup.status = "ARRIVED"
        detail = f"Your courier has arrived at {pickup.shop.name} and is collecting your products."
        record_order_event(db, order_id=order.id, actor_user_id=courier.id, event_type="SHOP_ARRIVED", detail=detail)
        create_notification(db, user_id=order.customer_id, order_id=order.id, event_type="SHOP_ARRIVED",
                            dedup_key=f"arrived:{pickup.id}", title="Courier reached the shop", body=detail)
        db.commit()
    return get_order_for_view(db, order.id)


def finalize_collection_price(db: Session, order: Order) -> None:
    """Freeze the receipt-backed total once; fees quoted at checkout stay fixed."""
    if order.pricing_mode != "AFTER_COLLECTION" or order.price_finalized_at:
        return
    pickups = order.pickups
    if not pickups or any(p.status != PickupStatus.PICKED_UP or not p.purchase or
                          p.purchase.actual_amount is None or p.purchase.status == "APPROVAL_REQUIRED" for p in pickups):
        raise HTTPException(409, "Complete every receipt-backed purchase and review price differences first")
    order.items_subtotal = sum((p.purchase.actual_amount for p in pickups), Decimal("0.00"))
    # delivery_fee already includes any delivery discount from the quote.
    order.total_amount = (order.items_subtotal + order.delivery_fee + order.platform_fee +
                          order.tax_amount).quantize(Decimal("0.01"))
    amount_paise = int(order.total_amount * 100)
    provider = create_provider_order(receipt=f"onecart_final_{order.id}", amount_paise=amount_paise, currency="INR")
    db.add(Payment(order_id=order.id, provider="razorpay", provider_order_id=provider.provider_order_id,
                   amount_paise=amount_paise, currency="INR", status=PaymentStatus.PENDING,
                   verification_mode=provider.verification_mode))
    order.price_finalized_at = utcnow()
    upsert_order_settlement(db, order=order, refunded_paise=0)
    detail = f"All products collected. Final bill INR {order.total_amount}. Review the shop amounts and pay before handover."
    record_order_event(db, order_id=order.id, event_type="PRICE_FINALIZED", detail=detail)
    create_notification(db, user_id=order.customer_id, order_id=order.id, event_type="PRICE_FINALIZED",
                        dedup_key=f"final_price:{order.id}", title="Your final bill is ready", body=detail)


def toggle_pickup_item_check(
    db: Session,
    *,
    courier: User,
    order_id: int,
    pickup_id: int,
    item_id: int,
    is_picked: bool,
) -> Order:
    """Toggle an individual item on a shop's pickup checklist."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.courier_id != courier.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not the assigned courier for this order")
    if order.status not in {OrderStatus.COURIER_ACCEPTED, OrderStatus.OUT_FOR_DELIVERY}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Order is not in active pickup phase")

    pickup = db.scalar(
        select(Pickup).where(Pickup.id == pickup_id, Pickup.order_id == order.id).with_for_update()
    )
    if pickup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pickup not found for this order")

    if pickup.status == PickupStatus.PICKED_UP:
        raise HTTPException(409, "Collected products cannot be changed")
    if order.pricing_mode == "AFTER_COLLECTION" and pickup.arrived_at is None:
        raise HTTPException(409, "Mark arrival at the shop before collecting products")

    item = db.scalar(
        select(OrderItem).where(OrderItem.id == item_id, OrderItem.pickup_id == pickup.id).with_for_update()
    )
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Checklist item not found")

    item.is_picked = is_picked
    item.picked_at = utcnow() if is_picked else None
    db.commit()
    return get_order_for_view(db, order.id)


def record_shop_purchase(
    db: Session,
    *,
    courier: User,
    order_id: int,
    pickup_id: int,
    req: RecordPurchaseRequest,
) -> Order:
    """Record actual shop purchase amount, payment method, and receipt details."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.courier_id != courier.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not the assigned courier for this order")
    if order.status not in {OrderStatus.COURIER_ACCEPTED, OrderStatus.OUT_FOR_DELIVERY}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Order is not in active purchase phase")

    pickup = db.execute(
        select(Pickup).where(Pickup.id == pickup_id, Pickup.order_id == order.id).options(joinedload(Pickup.items))
    ).unique().scalar_one_or_none()
    if pickup is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pickup not found for this order")

    purchase = db.scalar(select(ShopPurchase).where(ShopPurchase.pickup_id == pickup.id).with_for_update())
    if purchase is None:
        est = sum(
            (Decimal(i.unit_price_at_checkout) * i.quantity for i in pickup.items),
            Decimal("0.00"),
        ).quantize(Decimal("0.01"))
        purchase = ShopPurchase(
            order_id=order.id,
            pickup_id=pickup.id,
            shop_id=pickup.shop_id,
            estimated_amount=est,
            status=PurchaseStatus.PENDING,
        )
        db.add(purchase)
        db.flush()

    actual = Decimal(req.actual_amount).quantize(Decimal("0.01"))
    doc = db.get(ScannedDocument, req.document_id) if req.document_id is not None else None
    if req.document_id is not None and (doc is None or doc.order_id != order.id or doc.pickup_id != pickup.id or doc.uploaded_by_user_id != courier.id or doc.doc_type != "SHOP_RECEIPT"):
        raise HTTPException(400, "Receipt must have been uploaded by this courier against this pickup")
    if req.payment_method == "COURIER_CASH" and doc is None:
        raise HTTPException(400, "Courier-paid purchases require a receipt")
    if order.pricing_mode == "AFTER_COLLECTION":
        if pickup.arrived_at is None:
            raise HTTPException(409, "Mark arrival at the shop first")
        if doc is None:
            raise HTTPException(400, "Attach the shop receipt before recording the final purchase amount")
    if purchase.actual_amount is not None:
        if purchase.actual_amount == actual and purchase.payment_method == req.payment_method and (doc is None or doc.purchase_id == purchase.id):
            return get_order_for_view(db, order.id)
        raise HTTPException(409, "Purchase already recorded. Operations must make an audited adjustment.")
    purchase.courier_id = courier.id
    purchase.actual_amount = actual
    purchase.variance_amount = (actual - Decimal(purchase.estimated_amount)).quantize(Decimal("0.01"))
    purchase.payment_method = req.payment_method
    purchase.receipt_number = req.receipt_number.strip() if req.receipt_number else None
    purchase.notes = req.notes.strip() if req.notes else None
    purchase.status = "APPROVAL_REQUIRED" if purchase.variance_amount > 0 else PurchaseStatus.PURCHASED
    purchase.purchased_at = utcnow()
    if doc is not None:
        doc.purchase_id = purchase.id
    if req.payment_method == "COURIER_CASH":
        credit(db, courier_id=courier.id, order_id=order.id, purchase_id=purchase.id, kind="PURCHASE_REIMBURSEMENT",
               amount_paise=int(actual * 100), source_key=f"purchase:{purchase.id}", reason="Receipt-backed courier-paid purchase",
               status="HELD" if purchase.variance_amount > 0 else "PENDING", actor_id=courier.id)
    create_notification(db, user_id=order.customer_id, order_id=order.id, event_type="PURCHASE_RECORDED",
        dedup_key=f"purchase_recorded:{purchase.id}", title="Store purchase recorded", body=f"Purchase at {pickup.shop.name}: INR {actual}. Status: {purchase.status}.")
    db.flush()
    shop_name = pickup.shop.name if pickup.shop else f"Shop #{pickup.shop_id}"
    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=courier.id,
        event_type="SHOP_PURCHASE_RECORDED",
        detail=f"Recorded purchase at {shop_name}: actual INR {actual} (est. INR {purchase.estimated_amount}) via {req.payment_method}.",
    )
    db.commit()
    return get_order_for_view(db, order.id)


def confirm_shop_pickup(
    db: Session,
    *,
    courier: User,
    order_id: int,
    pickup_id: int,
) -> Order:
    """Confirm pickup for a single shop; after all shops are picked up, issue OTP and go Out for Delivery."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.courier_id != courier.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not the assigned courier for this order")
    if order.status not in {OrderStatus.COURIER_ACCEPTED, OrderStatus.OUT_FOR_DELIVERY}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot confirm pickup while order is {order.status}",
        )

    pickups = list(
        db.execute(
            select(Pickup)
            .where(Pickup.order_id == order.id)
            .order_by(Pickup.id.asc())
            .with_for_update()
        )
        .scalars()
        .all()
    )
    target = next((p for p in pickups if p.id == pickup_id), None)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pickup record not found for this order")

    if target.status == PickupStatus.PICKED_UP:
        return get_order_for_view(db, order.id)

    if order.pricing_mode == "AFTER_COLLECTION":
        quick_mvp = (
            os.getenv("ALLOW_MVP_QUICK_PICKUP", "false").lower() == "true"
            and os.getenv("ENVIRONMENT", "development").lower() != "production"
        )
        if quick_mvp:
            now_mvp = utcnow()
            if target.arrived_at is None:
                target.arrived_at = now_mvp
            purchase = db.scalar(select(ShopPurchase).where(ShopPurchase.pickup_id == target.id).with_for_update())
            if purchase is None:
                est = sum(
                    (Decimal(i.unit_price_at_checkout) * i.quantity for i in target.items),
                    Decimal("0.00"),
                ).quantize(Decimal("0.01"))
                purchase = ShopPurchase(
                    order_id=order.id,
                    pickup_id=target.id,
                    shop_id=target.shop_id,
                    estimated_amount=est,
                    status=PurchaseStatus.PENDING,
                )
                db.add(purchase)
                db.flush()
            if purchase.actual_amount is None:
                purchase.courier_id = courier.id
                purchase.actual_amount = Decimal(purchase.estimated_amount).quantize(Decimal("0.01"))
                purchase.variance_amount = Decimal("0.00")
                purchase.payment_method = "COMPANY_CARD"
                purchase.receipt_number = f"MVP-{order.id}-{target.id}"
                purchase.notes = "Auto-recorded at MVP pickup confirmation"
                purchase.status = PurchaseStatus.PURCHASED
                purchase.purchased_at = now_mvp
            elif purchase.status == "APPROVAL_REQUIRED":
                raise HTTPException(409, "Operations must review the higher shop price before collection is confirmed")
            for item in target.items:
                if not item.is_picked:
                    item.is_picked = True
                    item.picked_at = now_mvp
            db.flush()
        else:
            if target.arrived_at is None or not target.purchase or target.purchase.actual_amount is None:
                raise HTTPException(409, "Mark arrival and record the receipt-backed purchase first")
            if target.purchase.status == "APPROVAL_REQUIRED":
                raise HTTPException(409, "Operations must review the higher shop price before collection is confirmed")
            if not all(item.is_picked for item in target.items):
                raise HTTPException(409, "Check every collected product before confirming pickup")

    now = utcnow()
    target.status = PickupStatus.PICKED_UP
    target.picked_up_at = now
    for item in target.items:
        if not item.is_picked:
            item.is_picked = True
            item.picked_at = now
    shop_name = target.shop.name if target.shop else f"Shop #{target.shop_id}"

    upsert_order_settlement(db, order=order, refunded_paise=0)

    completed_count = sum(1 for p in pickups if p.status == PickupStatus.PICKED_UP)
    total_count = len(pickups)
    progress_label = f"{completed_count} of {total_count}"

    create_notification(
        db,
        user_id=order.customer_id,
        order_id=order.id,
        event_type="PICKUP_COMPLETED",
        dedup_key=f"pickup:{target.id}",
        title=f"Pickup {progress_label} completed · {shop_name}",
        body=(
            f"Your courier completed pickup at {shop_name} ({progress_label} stops done) for Order #{order.id}."
            + (" All items collected — preparing final bill & handover." if completed_count == total_count else " Heading to the next shop.")
        ),
    )
    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=courier.id,
        event_type="PICKUP_COMPLETED",
        detail=f"Pickup {progress_label} (#{target.id}, {shop_name}) confirmed.",
    )

    if pickups and all(p.status == PickupStatus.PICKED_UP for p in pickups):
        finalize_collection_price(db, order)
        settings = get_settings()
        order.status = OrderStatus.OUT_FOR_DELIVERY

        existing_otp = db.scalar(select(DeliveryOtp).where(DeliveryOtp.order_id == order.id))
        if existing_otp is None:
            otp_code = generate_otp_code()
            db.add(
                DeliveryOtp(
                    order_id=order.id,
                    code_digest=hash_otp_code(order.id, otp_code),
                    code_encrypted=encrypt_otp_for_customer(order.id, otp_code),
                    failed_attempts=0,
                    max_attempts=settings.otp_max_attempts,
                    expires_at=now + timedelta(seconds=settings.otp_ttl_seconds),
                )
            )

        create_notification(
            db,
            user_id=order.customer_id,
            order_id=order.id,
            event_type="OUT_FOR_DELIVERY",
            dedup_key=f"out_for_delivery:{order.id}",
            title=f"Order #{order.id} Out for Delivery",
            body="All shop pickups are complete. Share your delivery OTP with the courier on arrival.",
        )
        record_order_event(
            db,
            order_id=order.id,
            actor_user_id=courier.id,
            event_type="OUT_FOR_DELIVERY",
            detail="All pickups confirmed; order is Out for Delivery and delivery OTP issued.",
        )

    db.commit()
    return get_order_for_view(db, order.id)


def refresh_customer_delivery_otp(db: Session, *, customer: User, order_id: int) -> Order:
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(404, "Order not found")
    if order.customer_id != customer.id:
        raise HTTPException(403, "You do not own this order")
    if order.status != OrderStatus.OUT_FOR_DELIVERY or not order.payment or order.payment.status != PaymentStatus.VERIFIED:
        raise HTTPException(409, "A delivery code is available after payment while your order is out for delivery")
    otp = db.scalar(select(DeliveryOtp).where(DeliveryOtp.order_id == order.id).with_for_update())
    if otp is None or otp.consumed_at or otp.verified_at:
        raise HTTPException(409, "A new delivery code is not available for this order")
    now = utcnow()
    if otp.expires_at <= now:
        code = generate_otp_code()
        otp.code_digest = hash_otp_code(order.id, code)
        otp.code_encrypted = encrypt_otp_for_customer(order.id, code)
        otp.failed_attempts = 0
        otp.expires_at = now + timedelta(seconds=get_settings().otp_ttl_seconds)
        record_order_event(db, order_id=order.id, actor_user_id=customer.id,
                           event_type="DELIVERY_CODE_RENEWED", detail="Customer renewed the expired delivery code.")
        db.commit()
    return get_order_for_view(db, order.id)


def verify_delivery_otp(
    db: Session,
    *,
    courier: User,
    order_id: int,
    otp_code: str,
) -> dict:
    """Validate customer OTP with expiry and attempt limits before enabling Mark Delivered."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.courier_id != courier.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not the assigned courier for this order")
    if order.pricing_mode == "AFTER_COLLECTION" and (order.payment is None or order.payment.status != PaymentStatus.VERIFIED):
        raise HTTPException(409, "Customer must pay the final bill before delivery handover")
    if order.status != OrderStatus.OUT_FOR_DELIVERY:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="OTP verification is only permitted when order is Out for Delivery",
        )

    pickups = list(db.execute(select(Pickup).where(Pickup.order_id == order.id)).scalars().all())
    if not pickups or not all(p.status == PickupStatus.PICKED_UP for p in pickups):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="All shop pickups must be completed before OTP verification",
        )

    otp_rec = db.scalar(select(DeliveryOtp).where(DeliveryOtp.order_id == order.id).with_for_update())
    if otp_rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Delivery OTP not found")
    if otp_rec.consumed_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Delivery OTP already consumed")

    if otp_rec.verified_at is not None:
        return {"verified": True, "verified_at": otp_rec.verified_at}

    now = utcnow()
    if otp_rec.expires_at <= now:
        record_order_event(
            db,
            order_id=order.id,
            actor_user_id=courier.id,
            event_type="OTP_EXPIRED",
            detail="Courier submitted OTP after expiry window.",
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Delivery OTP has expired")

    if otp_rec.failed_attempts >= otp_rec.max_attempts:
        record_order_event(
            db,
            order_id=order.id,
            actor_user_id=courier.id,
            event_type="OTP_ATTEMPTS_EXCEEDED",
            detail="Delivery OTP verification locked after maximum failed attempts.",
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="OTP verification attempt limit exceeded",
        )

    if not verify_otp_digest(order.id, otp_code, otp_rec.code_digest):
        otp_rec.failed_attempts += 1
        remaining = max(0, otp_rec.max_attempts - otp_rec.failed_attempts)
        record_order_event(
            db,
            order_id=order.id,
            actor_user_id=courier.id,
            event_type="OTP_INVALID",
            detail=f"Invalid OTP attempt ({otp_rec.failed_attempts}/{otp_rec.max_attempts}).",
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid OTP ({remaining} attempts remaining)",
        )

    otp_rec.verified_at = now
    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=courier.id,
        event_type="OTP_VERIFIED",
        detail="Customer delivery OTP verified on server.",
    )
    db.commit()
    return {"verified": True, "verified_at": otp_rec.verified_at}


def complete_delivery(
    db: Session,
    *,
    courier: User,
    order_id: int,
) -> Order:
    """Enforce verified OTP & all pickups, record Delivered once, consume stock, and release courier."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.courier_id != courier.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not the assigned courier for this order")

    if order.pricing_mode == "AFTER_COLLECTION" and (order.payment is None or order.payment.status != PaymentStatus.VERIFIED):
        raise HTTPException(409, "Customer must pay the final bill before delivery handover")
    if order.status == OrderStatus.DELIVERED:
        return get_order_for_view(db, order.id)

    if order.status != OrderStatus.OUT_FOR_DELIVERY:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Order #{order.id} must be Out for Delivery before marking Delivered",
        )

    pickups = list(
        db.execute(
            select(Pickup)
            .where(Pickup.order_id == order.id)
            .options(joinedload(Pickup.items))
        )
        .unique()
        .scalars()
        .all()
    )
    if not pickups or not all(p.status == PickupStatus.PICKED_UP for p in pickups):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="All shop pickups must be completed before marking Delivered",
        )

    otp_rec = db.scalar(select(DeliveryOtp).where(DeliveryOtp.order_id == order.id).with_for_update())
    if otp_rec is None or otp_rec.verified_at is None or otp_rec.consumed_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Customer OTP must be verified on the server before marking Delivered",
        )

    now = utcnow()
    otp_rec.consumed_at = now
    order.status = OrderStatus.DELIVERED
    order.delivered_at = now

    # Convert reserved stock to delivered (consumed).
    inv_quantities: dict[int, int] = defaultdict(int)
    for pickup in pickups:
        for item in pickup.items:
            inv_quantities[item.inventory_id] += item.quantity

    if inv_quantities:
        inventories = list(
            db.execute(
                select(ShopInventory)
                .where(ShopInventory.id.in_(sorted(inv_quantities.keys())))
                .order_by(ShopInventory.id.asc())
                .with_for_update()
            )
            .scalars()
            .all()
        )
        for inv in inventories:
            qty = inv_quantities[inv.id]
            inv.reserved_qty = max(0, inv.reserved_qty - qty)
            inv.on_hand_qty = max(0, inv.on_hand_qty - qty)

    active_offer = db.scalar(
        select(CourierOffer)
        .where(
            CourierOffer.order_id == order.id,
            CourierOffer.courier_id == courier.id,
            CourierOffer.status == CourierOfferStatus.ACCEPTED,
        )
        .with_for_update()
    )
    if active_offer is not None:
        active_offer.status = CourierOfferStatus.COMPLETED
        active_offer.completed_at = now

    settlement = upsert_order_settlement(db, order=order, refunded_paise=0)
    credit(db, courier_id=courier.id, order_id=order.id, kind="DELIVERY_EARNING", amount_paise=settlement.courier_payout_paise,
           source_key=f"delivery:{order.id}", reason="OTP-verified delivery", actor_id=courier.id)

    create_notification(
        db,
        user_id=order.customer_id,
        order_id=order.id,
        event_type="ORDER_DELIVERED",
        dedup_key=f"delivered:customer:{order.id}",
        title=f"Order #{order.id} Delivered",
        body="Your order has been delivered and confirmed with your OTP.",
    )
    create_notification(
        db,
        user_id=courier.id,
        order_id=order.id,
        event_type="ORDER_DELIVERED",
        dedup_key=f"delivered:courier:{order.id}",
        title=f"Delivery #{order.id} Completed",
        body="Handover complete. You are now free for the next queued delivery.",
    )
    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=courier.id,
        event_type="ORDER_DELIVERED",
        detail="Delivery completed; tracking stopped and courier released.",
    )
    db.commit()
    return get_order_for_view(db, order.id)
