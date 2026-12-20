"""Customer order quote, checkout, list, detail/tracking, and cancellation endpoints."""

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.models import (
    CourierOffer,
    Order,
    OrderItem,
    Pickup,
    ShopInventory,
    ShopPurchase,
    User,
    UserRole,
)
from app.schemas import (
    CancelOrderRequest,
    CheckoutRequest,
    OrderDetailOut,
    QuoteRequest,
    QuoteResponse,
)
from app.security import require_role
from app.services.orders import calculate_quote, get_order_for_view, place_checkout_order, refresh_customer_delivery_otp
from app.services.refunds import cancel_order
from app.services.serializers import serialize_order

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])


@router.post("/{order_id}/otp/refresh", response_model=OrderDetailOut)
def refresh_delivery_code(order_id: int, customer: User = Depends(require_role(UserRole.CUSTOMER)),
                          db: Session = Depends(get_db)) -> OrderDetailOut:
    return serialize_order(refresh_customer_delivery_otp(db, customer=customer, order_id=order_id),
                           include_customer_otp=True, include_events=True)


@router.post("/quote", response_model=QuoteResponse)
def quote_order(
    req: QuoteRequest,
    _: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> QuoteResponse:
    """Validate multi-location cart selection and compute server-authoritative total with fees."""
    return calculate_quote(db, req.items)


@router.post("/checkout", response_model=OrderDetailOut, status_code=status.HTTP_201_CREATED)
def checkout_order(
    req: CheckoutRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Place a multi-location order with idempotency, pricing breakdown, and inventory reservation."""
    order, created = place_checkout_order(
        db,
        customer=customer,
        req=req,
        idempotency_key=idempotency_key,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return serialize_order(order, include_customer_otp=True, include_events=True)


@router.get("", response_model=list[OrderDetailOut])
def list_customer_orders(
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> list[OrderDetailOut]:
    """List orders placed by the authenticated customer."""
    orders = list(
        db.execute(
            select(Order)
            .where(Order.customer_id == customer.id)
            .order_by(Order.id.desc())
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
        .unique()
        .scalars()
        .all()
    )
    return [serialize_order(o, include_customer_otp=True, include_events=True) for o in orders]


@router.get("/{order_id}", response_model=OrderDetailOut)
def get_customer_order(
    order_id: int,
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Fetch full status, pickup progress, tracking position, and OTP (if Out for Delivery) for an owned order."""
    order = get_order_for_view(db, order_id)
    if order.customer_id != customer.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not own this order")
    return serialize_order(order, include_customer_otp=True, include_events=True)


@router.post("/{order_id}/cancel", response_model=OrderDetailOut)
def cancel_customer_order(
    order_id: int,
    req: CancelOrderRequest,
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Cancel an owned order prior to Out for Delivery and request refund if paid."""
    order = cancel_order(db, actor=customer, order_id=order_id, reason=req.reason)
    return serialize_order(order, include_customer_otp=True, include_events=True)
