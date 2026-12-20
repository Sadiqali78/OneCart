"""Settlement ledger and operational reporting service."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    CourierOffer,
    CourierOfferStatus,
    Order,
    OrderStatus,
    PaymentStatus,
    Refund,
    RefundStatus,
    Settlement,
    SettlementStatus,
    ShopPurchase,
    User,
    UserRole,
    utcnow,
)
from app.schemas import CourierPerformanceOut, ReportsSummaryOut

_TWO = Decimal("0.01")


def _paise(amount: Decimal) -> int:
    return int((Decimal(amount) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _inr(paise: int) -> Decimal:
    return (Decimal(paise) / Decimal("100")).quantize(_TWO, rounding=ROUND_HALF_UP)


def upsert_order_settlement(
    db: Session,
    *,
    order: Order,
    refunded_paise: int | None = None,
) -> Settlement:
    """Create or refresh the financial settlement breakdown for an order."""
    purchases = list(
        db.execute(select(ShopPurchase).where(ShopPurchase.order_id == order.id))
        .scalars()
        .all()
    )
    if refunded_paise is None:
        processed_refunds = list(
            db.execute(
                select(Refund).where(
                    Refund.order_id == order.id,
                    Refund.status == RefundStatus.PROCESSED,
                )
            )
            .scalars()
            .all()
        )
        refunded_paise = sum(r.amount_paise for r in processed_refunds)

    items_subtotal_paise = _paise(order.items_subtotal)
    if items_subtotal_paise == 0:
        items_subtotal_paise = _paise(order.total_amount)

    shop_actual_cost_paise = 0
    for p in purchases:
        amt = p.actual_amount if p.actual_amount is not None else p.estimated_amount
        shop_actual_cost_paise += _paise(amt)

    delivery_fee_paise = _paise(order.delivery_fee)
    platform_fee_paise = _paise(order.platform_fee)
    gross_customer_paise = _paise(order.total_amount)

    # Courier payout: 80% of delivery fee (minimum Rs 25.00 when order delivered).
    if order.status == OrderStatus.DELIVERED:
        courier_payout_paise = max(2500, int(delivery_fee_paise * 0.8))
    else:
        courier_payout_paise = 0

    net_platform_paise = (
        gross_customer_paise
        - shop_actual_cost_paise
        - courier_payout_paise
        - refunded_paise
    )

    settlement = db.scalar(select(Settlement).where(Settlement.order_id == order.id).with_for_update())
    if settlement is None:
        settlement = Settlement(
            order_id=order.id,
            gross_customer_paise=gross_customer_paise,
            items_subtotal_paise=items_subtotal_paise,
            shop_actual_cost_paise=shop_actual_cost_paise,
            delivery_fee_paise=delivery_fee_paise,
            platform_fee_paise=platform_fee_paise,
            courier_payout_paise=courier_payout_paise,
            refunded_paise=refunded_paise,
            net_platform_paise=net_platform_paise,
            status=SettlementStatus.PENDING,
        )
        db.add(settlement)
    else:
        settlement.gross_customer_paise = gross_customer_paise
        settlement.items_subtotal_paise = items_subtotal_paise
        settlement.shop_actual_cost_paise = shop_actual_cost_paise
        settlement.delivery_fee_paise = delivery_fee_paise
        settlement.platform_fee_paise = platform_fee_paise
        settlement.courier_payout_paise = courier_payout_paise
        settlement.refunded_paise = refunded_paise
        settlement.net_platform_paise = net_platform_paise

    return settlement


def mark_settlement_settled(db: Session, *, order_id: int) -> Settlement:
    """Mark an order's settlement ledger entry as SETTLED."""
    settlement = db.scalar(select(Settlement).where(Settlement.order_id == order_id).with_for_update())
    if settlement is None:
        order = db.get(Order, order_id)
        if order is None:
            from fastapi import HTTPException, status

            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
        settlement = upsert_order_settlement(db, order=order)
        db.flush()

    settlement.status = SettlementStatus.SETTLED
    settlement.settled_at = utcnow()
    db.commit()
    db.refresh(settlement)
    return settlement


def build_reports_summary(db: Session) -> ReportsSummaryOut:
    """Aggregate revenue, order funnel, purchase variance, and courier performance."""
    orders = list(
        db.execute(
            select(Order)
            .options(joinedload(Order.payment), joinedload(Order.settlement))
        )
        .unique()
        .scalars()
        .all()
    )
    refunds = list(
        db.execute(select(Refund).where(Refund.status == RefundStatus.PROCESSED))
        .scalars()
        .all()
    )
    purchases = list(db.execute(select(ShopPurchase)).scalars().all())
    couriers = list(
        db.execute(select(User).where(User.role == UserRole.COURIER).order_by(User.id.asc()))
        .scalars()
        .all()
    )
    offers = list(db.execute(select(CourierOffer)).scalars().all())

    status_breakdown: dict[str, int] = {}
    for o in orders:
        status_breakdown[o.status] = status_breakdown.get(o.status, 0) + 1

    paid_orders = [o for o in orders if o.payment is not None and o.payment.status == PaymentStatus.VERIFIED]
    gmv_paise = sum(_paise(o.total_amount) for o in paid_orders)
    items_rev_paise = sum(_paise(o.items_subtotal) for o in paid_orders)
    delivery_paise = sum(_paise(o.delivery_fee) for o in paid_orders)
    platform_paise = sum(_paise(o.platform_fee) for o in paid_orders)
    tax_paise = sum(_paise(o.tax_amount) for o in paid_orders)
    refunds_paise = sum(r.amount_paise for r in refunds)

    variance_paise = sum(
        _paise(p.variance_amount) for p in purchases if p.variance_amount is not None
    )
    net_platform_paise = delivery_paise + platform_paise - refunds_paise - variance_paise

    courier_rows: list[CourierPerformanceOut] = []
    for c in couriers:
        c_offers = [of for of in offers if of.courier_id == c.id]
        accepted = sum(
            1 for of in c_offers if of.status in {CourierOfferStatus.ACCEPTED, CourierOfferStatus.COMPLETED}
        )
        declined = sum(1 for of in c_offers if of.status == CourierOfferStatus.DECLINED)
        expired = sum(1 for of in c_offers if of.status == CourierOfferStatus.EXPIRED)
        total = len(c_offers)
        rate = round((accepted / total) * 100.0, 1) if total > 0 else 0.0

        c_delivered = [
            o for o in orders if o.courier_id == c.id and o.status == OrderStatus.DELIVERED
        ]
        durations = [
            (o.delivered_at - o.accepted_at).total_seconds() / 60.0
            for o in c_delivered
            if o.delivered_at is not None and o.accepted_at is not None
        ]
        avg_mins = round(sum(durations) / len(durations), 1) if durations else None
        payout_paise = sum(
            o.settlement.courier_payout_paise
            for o in c_delivered
            if o.settlement is not None
        )
        courier_rows.append(
            CourierPerformanceOut(
                courier_id=c.id,
                full_name=c.full_name,
                email=c.email,
                is_available=c.is_available,
                offers_total=total,
                offers_accepted=accepted,
                offers_declined=declined,
                offers_expired=expired,
                acceptance_rate_pct=rate,
                deliveries_completed=len(c_delivered),
                avg_delivery_minutes=avg_mins,
                total_payout_inr=_inr(payout_paise),
            )
        )

    return ReportsSummaryOut(
        total_orders=len(orders),
        delivered_orders=status_breakdown.get(OrderStatus.DELIVERED, 0),
        cancelled_orders=status_breakdown.get(OrderStatus.CANCELLED, 0),
        refunded_orders=status_breakdown.get(OrderStatus.REFUNDED, 0),
        gmv_inr=_inr(gmv_paise),
        items_revenue_inr=_inr(items_rev_paise),
        delivery_fees_inr=_inr(delivery_paise),
        platform_fees_inr=_inr(platform_paise),
        tax_collected_inr=_inr(tax_paise),
        refunds_total_inr=_inr(refunds_paise),
        purchase_variance_inr=_inr(variance_paise),
        net_platform_revenue_inr=_inr(net_platform_paise),
        status_breakdown=status_breakdown,
        courier_performance=courier_rows,
    )
