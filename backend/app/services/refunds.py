"""Order cancellation and refund management service."""

from __future__ import annotations

from collections import defaultdict
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    CourierOffer,
    CourierOfferStatus,
    DispatchJob,
    DispatchJobStatus,
    Order,
    OrderStatus,
    Payment,
    PaymentStatus,
    Pickup,
    Refund,
    RefundStatus,
    ShopInventory,
    ShopPurchase,
    User,
    UserRole,
    utcnow,
)
from app.services.notifications import create_notification, record_order_event
from app.services.orders import get_order_for_view
from app.services.reporting import upsert_order_settlement


def _release_reserved_stock(db: Session, order: Order) -> None:
    """Release reserved stock for cancelled orders."""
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
    qty_by_inv: dict[int, int] = defaultdict(int)
    for pickup in pickups:
        for item in pickup.items:
            qty_by_inv[item.inventory_id] += item.quantity

    if not qty_by_inv:
        return
    inventories = list(
        db.execute(
            select(ShopInventory)
            .where(ShopInventory.id.in_(sorted(qty_by_inv.keys())))
            .order_by(ShopInventory.id.asc())
            .with_for_update()
        )
        .scalars()
        .all()
    )
    for inv in inventories:
        inv.reserved_qty = max(0, inv.reserved_qty - qty_by_inv[inv.id])


def cancel_order(
    db: Session,
    *,
    actor: User,
    order_id: int,
    reason: str,
) -> Order:
    """Cancel an order, release reserved stock/courier, and open a refund if paid."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

    if actor.role == UserRole.CUSTOMER:
        if order.customer_id != actor.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not own this order")
        if order.pricing_mode == "AFTER_COLLECTION" and any(p.actual_amount is not None for p in db.scalars(select(ShopPurchase).where(ShopPurchase.order_id == order.id))):
            raise HTTPException(409, "Products have already been purchased. Contact support to arrange cancellation.")
        if order.status in {OrderStatus.OUT_FOR_DELIVERY, OrderStatus.DELIVERED, OrderStatus.REFUNDED}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Customers cannot cancel orders in status {order.status}",
            )
    elif actor.role != UserRole.ADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to cancel orders")

    if order.status in {OrderStatus.DELIVERED, OrderStatus.REFUNDED}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel order in status {order.status}",
        )
    if order.status in {OrderStatus.CANCELLED, OrderStatus.REFUND_PENDING}:
        return get_order_for_view(db, order.id)

    now = utcnow()
    _release_reserved_stock(db, order)

    job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == order.id).with_for_update())
    if job is not None and job.status in {DispatchJobStatus.QUEUED, DispatchJobStatus.OFFERED}:
        job.status = DispatchJobStatus.CANCELLED

    open_offers = list(
        db.execute(
            select(CourierOffer)
            .where(
                CourierOffer.order_id == order.id,
                CourierOffer.status.in_([CourierOfferStatus.PENDING, CourierOfferStatus.ACCEPTED]),
            )
            .with_for_update()
        )
        .scalars()
        .all()
    )
    affected_courier_ids: list[int] = []
    for offer in open_offers:
        offer.status = CourierOfferStatus.CANCELLED
        offer.responded_at = now
        affected_courier_ids.append(offer.courier_id)

    order.courier_id = None
    order.cancelled_at = now
    order.cancellation_reason = reason.strip()
    order.cancelled_by_user_id = actor.id

    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).with_for_update())
    if payment is not None and payment.status == PaymentStatus.VERIFIED:
        order.status = OrderStatus.REFUND_PENDING
        existing_refund = db.scalar(
            select(Refund).where(
                Refund.order_id == order.id,
                Refund.status.in_([RefundStatus.REQUESTED, RefundStatus.APPROVED, RefundStatus.PROCESSED]),
            )
        )
        if existing_refund is None:
            db.add(
                Refund(
                    order_id=order.id,
                    payment_id=payment.id,
                    requested_by_user_id=actor.id,
                    refund_type="FULL",
                    reason=reason.strip(),
                    amount_paise=payment.amount_paise,
                    status=RefundStatus.REQUESTED,
                )
            )
        detail = f"Order cancelled ({reason.strip()}); full refund requested."
    else:
        order.status = OrderStatus.CANCELLED
        detail = f"Order cancelled ({reason.strip()}) prior to payment capture."

    create_notification(
        db,
        user_id=order.customer_id,
        order_id=order.id,
        event_type="ORDER_CANCELLED",
        dedup_key=f"cancelled:customer:{order.id}",
        title=f"Order #{order.id} Cancelled",
        body=detail,
    )
    for cid in set(affected_courier_ids):
        create_notification(
            db,
            user_id=cid,
            order_id=order.id,
            event_type="ORDER_CANCELLED",
            dedup_key=f"cancelled:courier:{order.id}:{cid}",
            title=f"Assignment #{order.id} Cancelled",
            body="This order was cancelled. You are free for new offers.",
        )

    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=actor.id,
        event_type="ORDER_CANCELLED",
        detail=detail,
    )
    db.commit()
    return get_order_for_view(db, order.id)


def process_refund(
    db: Session,
    *,
    admin: User,
    order_id: int,
    refund_type: str,
    amount_paise: int | None,
    reason: str,
    approve: bool,
) -> Order:
    """Create or process a full/partial refund for an order."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

    if order.status not in {OrderStatus.CANCELLED, OrderStatus.REFUND_PENDING, OrderStatus.REFUNDED, OrderStatus.DELIVERED}:
        raise HTTPException(409, "Cancel an active order before issuing its refund")

    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).with_for_update())
    if payment is None or payment.status != PaymentStatus.VERIFIED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot issue refund for an order without a verified payment",
        )

    existing_processed = list(
        db.execute(
            select(Refund).where(
                Refund.order_id == order.id,
                Refund.status == RefundStatus.PROCESSED,
            )
        )
        .scalars()
        .all()
    )
    already_refunded_paise = sum(r.amount_paise for r in existing_processed)
    remaining_paise = max(0, payment.amount_paise - already_refunded_paise)
    if remaining_paise == 0:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Order payment is already fully refunded")

    target_paise = remaining_paise if refund_type == "FULL" else (amount_paise or remaining_paise)
    if target_paise <= 0 or target_paise > remaining_paise:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Refund amount ({target_paise} paise) exceeds refundable balance ({remaining_paise} paise)",
        )

    now = utcnow()
    pending_req = db.scalar(
        select(Refund)
        .where(
            Refund.order_id == order.id,
            Refund.status.in_([RefundStatus.REQUESTED, RefundStatus.APPROVED]),
        )
        .with_for_update()
    )
    if pending_req is None:
        pending_req = Refund(
            order_id=order.id,
            payment_id=payment.id,
            requested_by_user_id=admin.id,
            refund_type=refund_type,
            reason=reason.strip(),
            amount_paise=target_paise,
            status=RefundStatus.REQUESTED,
        )
        db.add(pending_req)
        db.flush()

    if not approve:
        pending_req.status = RefundStatus.REJECTED
        pending_req.approved_by_admin_id = admin.id
        record_order_event(
            db,
            order_id=order.id,
            actor_user_id=admin.id,
            event_type="REFUND_REJECTED",
            detail=f"Refund #{pending_req.id} rejected: {reason.strip()}",
        )
        db.commit()
        return get_order_for_view(db, order.id)

    pending_req.refund_type = refund_type
    pending_req.amount_paise = target_paise
    pending_req.reason = reason.strip()
    pending_req.approved_by_admin_id = admin.id
    pending_req.status = RefundStatus.PROCESSED
    pending_req.provider_refund_id = f"rfnd_fixture_{uuid.uuid4().hex[:14]}"
    pending_req.processed_at = now

    total_after = already_refunded_paise + target_paise
    if total_after >= payment.amount_paise and order.status in {
        OrderStatus.CANCELLED,
        OrderStatus.REFUND_PENDING,
        OrderStatus.PAYMENT_PENDING,
        OrderStatus.FINDING_COURIER,
        OrderStatus.AWAITING_COURIER_ACCEPTANCE,
        OrderStatus.COURIER_ACCEPTED,
        OrderStatus.OUT_FOR_DELIVERY,
        OrderStatus.DELIVERED,
    }:
        order.status = OrderStatus.REFUNDED

    upsert_order_settlement(db, order=order, refunded_paise=total_after)

    create_notification(
        db,
        user_id=order.customer_id,
        order_id=order.id,
        event_type="REFUND_PROCESSED",
        dedup_key=f"refund_processed:{pending_req.id}",
        title=f"Refund Processed — Order #{order.id}",
        body=f"INR {target_paise / 100:.2f} refunded ({refund_type}) via {pending_req.provider_refund_id}.",
    )
    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=admin.id,
        event_type="REFUND_PROCESSED",
        detail=f"Processed {refund_type} refund of INR {target_paise / 100:.2f} ({pending_req.provider_refund_id}).",
    )
    db.commit()
    return get_order_for_view(db, order.id)
