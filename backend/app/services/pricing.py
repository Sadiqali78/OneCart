"""Server-authoritative Pricing Engine for delivery charges and platform fees."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PricingConfig, utcnow
from app.schemas import PricingBreakdownOut, PricingConfigUpdateRequest

_TWO_PLACES = Decimal("0.01")


def _q(val: Decimal) -> Decimal:
    return val.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


def get_active_pricing_config(db: Session) -> PricingConfig:
    """Return the active pricing config, creating a sensible default if missing."""
    cfg = db.scalar(
        select(PricingConfig)
        .where(PricingConfig.is_active.is_(True))
        .order_by(PricingConfig.id.desc())
    )
    if cfg is None:
        cfg = PricingConfig(
            name="default",
            base_delivery_fee=Decimal("30.00"),
            extra_shop_fee=Decimal("15.00"),
            platform_fee_percent=Decimal("5.00"),
            min_platform_fee=Decimal("10.00"),
            tax_percent=Decimal("5.00"),
            free_delivery_threshold=Decimal("999.00"),
            is_active=True,
        )
        db.add(cfg)
        db.flush()
    return cfg


def compute_pricing_breakdown(
    db: Session,
    *,
    items_subtotal: Decimal,
    shop_count: int,
) -> PricingBreakdownOut:
    """Compute delivery charges, extra-shop fee, platform fee, tax, and grand total."""
    subtotal = _q(Decimal(items_subtotal))
    if subtotal <= Decimal("0.00") or shop_count <= 0:
        zero = Decimal("0.00")
        return PricingBreakdownOut(
            items_subtotal=zero,
            delivery_fee=zero,
            platform_fee=zero,
            tax_amount=zero,
            discount_amount=zero,
            total_amount=zero,
        )

    cfg = get_active_pricing_config(db)
    base_fee = Decimal(cfg.base_delivery_fee)
    is_multi_store = shop_count >= 2
    extra_shops = max(0, shop_count - 1)
    raw_delivery = _q(base_fee + Decimal(cfg.extra_shop_fee) * extra_shops)

    discount_amount = Decimal("0.00")
    delivery_fee = raw_delivery
    if subtotal >= Decimal(cfg.free_delivery_threshold) and raw_delivery > Decimal("0.00"):
        # Free base delivery above threshold; extra multi-shop pickup fee still applies.
        discount_amount = _q(base_fee)
        delivery_fee = _q(max(Decimal("0.00"), raw_delivery - discount_amount))

    # Multi-store platform fee applies ONLY when items are ordered from 2 or more stores.
    if is_multi_store:
        pct_fee = _q(subtotal * Decimal(cfg.platform_fee_percent) / Decimal("100"))
        platform_fee = max(pct_fee, _q(Decimal(cfg.min_platform_fee)))
    else:
        platform_fee = Decimal("0.00")
    tax_amount = _q((delivery_fee + platform_fee) * Decimal(cfg.tax_percent) / Decimal("100"))
    total_amount = _q(subtotal + delivery_fee + platform_fee + tax_amount)

    return PricingBreakdownOut(
        items_subtotal=subtotal,
        delivery_fee=delivery_fee,
        platform_fee=platform_fee,
        tax_amount=tax_amount,
        discount_amount=discount_amount,
        total_amount=total_amount,
    )


def update_pricing_config(
    db: Session,
    req: PricingConfigUpdateRequest,
) -> PricingConfig:
    """Update the active PricingConfig row."""
    cfg = get_active_pricing_config(db)
    cfg.base_delivery_fee = _q(req.base_delivery_fee)
    cfg.extra_shop_fee = _q(req.extra_shop_fee)
    cfg.platform_fee_percent = _q(req.platform_fee_percent)
    cfg.min_platform_fee = _q(req.min_platform_fee)
    cfg.tax_percent = _q(req.tax_percent)
    cfg.free_delivery_threshold = _q(req.free_delivery_threshold)
    cfg.updated_at = utcnow()
    db.commit()
    db.refresh(cfg)
    return cfg
