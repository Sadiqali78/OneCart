"""Courier workspace, offer accept/decline, tracking, checklist, purchase, and OTP delivery endpoints."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.models import (
    CourierOffer,
    CourierOfferStatus,
    Order,
    OrderStatus,
    PickupStatus,
    User,
    UserRole,
)
from app.schemas import (
    AvailabilityUpdateRequest,
    ChecklistItemToggleRequest,
    CourierWorkspaceOut,
    LocationUpdateRequest,
    OrderDetailOut,
    RecordPurchaseRequest,
    TrackingOut,
    UserSummary,
    VerifyOtpRequest,
)
from app.security import require_role
from app.services.dispatch import accept_courier_offer, decline_courier_offer
from app.services.orders import (
    arrive_at_shop,
    complete_delivery,
    confirm_shop_pickup,
    get_order_for_view,
    record_shop_purchase,
    toggle_pickup_item_check,
    verify_delivery_otp,
)
from app.services.serializers import serialize_offer, serialize_order, serialize_user
from app.services.tracking import record_courier_location

router = APIRouter(prefix="/api/v1/courier", tags=["courier"])


@router.post("/orders/{order_id}/pickups/{pickup_id}/arrive", response_model=OrderDetailOut)
def arrive(order_id: int, pickup_id: int, courier: User = Depends(require_role(UserRole.COURIER)),
           db: Session = Depends(get_db)) -> OrderDetailOut:
    return serialize_order(arrive_at_shop(db, courier=courier, order_id=order_id, pickup_id=pickup_id), include_events=True)


def _compute_next_action(order: Order | None, pending_offer: CourierOffer | None) -> str:
    if pending_offer is not None:
        return "RESPOND_TO_OFFER"
    if order is None:
        return "WAIT_FOR_OFFER"
    if order.status == OrderStatus.COURIER_ACCEPTED:
        pending_pickups = [p for p in order.pickups if p.status != PickupStatus.PICKED_UP]
        if pending_pickups:
            pickup = pending_pickups[0]
            if order.pricing_mode == "AFTER_COLLECTION":
                if pickup.arrived_at is None:
                    return f"ARRIVE_AT_SHOP:{pickup.id}"
                if not pickup.purchase or pickup.purchase.actual_amount is None:
                    return f"RECORD_PURCHASE:{pickup.id}"
                if pickup.purchase.status == "APPROVAL_REQUIRED":
                    return f"WAIT_FOR_PRICE_REVIEW:{pickup.id}"
                if not all(item.is_picked for item in pickup.items):
                    return f"CHECK_ITEMS:{pickup.id}"
            return f"CONFIRM_PICKUP:{pickup.id}"
        return "OUT_FOR_DELIVERY"
    if order.status == OrderStatus.OUT_FOR_DELIVERY:
        if order.pricing_mode == "AFTER_COLLECTION" and (order.payment is None or order.payment.status != "VERIFIED"):
            return "WAIT_FOR_CUSTOMER_PAYMENT"
        if order.delivery_otp is None or order.delivery_otp.verified_at is None:
            return "VERIFY_OTP"
        return "MARK_DELIVERED"
    return "WAIT_FOR_OFFER"


@router.post("/availability", response_model=UserSummary)
def update_availability(
    req: AvailabilityUpdateRequest,
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> UserSummary:
    """Toggle courier availability for receiving new offers."""
    courier.is_available = req.is_available
    db.commit()
    db.refresh(courier)
    return serialize_user(courier)


@router.get("/workspace", response_model=CourierWorkspaceOut)
def get_workspace(
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> CourierWorkspaceOut:
    """Return current pending offer or active assignment and one clear next action."""
    pending_offer = db.scalar(
        select(CourierOffer)
        .where(
            CourierOffer.courier_id == courier.id,
            CourierOffer.status == CourierOfferStatus.PENDING,
        )
        .options(joinedload(CourierOffer.courier))
    )
    pending_order = None
    if pending_offer is not None:
        pending_order = serialize_order(
            get_order_for_view(db, pending_offer.order_id),
            include_customer_otp=False,
            include_events=False,
        )

    active_offer = db.scalar(
        select(CourierOffer).where(
            CourierOffer.courier_id == courier.id,
            CourierOffer.status == CourierOfferStatus.ACCEPTED,
        )
    )
    active_order_orm = None
    active_order_out = None
    if active_offer is not None:
        active_order_orm = get_order_for_view(db, active_offer.order_id)
        active_order_out = serialize_order(
            active_order_orm,
            include_customer_otp=False,
            include_events=True,
        )

    return CourierWorkspaceOut(
        courier=serialize_user(courier),
        pending_offer=serialize_offer(pending_offer) if pending_offer else None,
        pending_offer_order=pending_order,
        active_assignment_id=active_offer.id if active_offer else None,
        active_order=active_order_out,
        next_action=_compute_next_action(active_order_orm, pending_offer),
    )


@router.post("/offers/{offer_id}/accept", response_model=OrderDetailOut)
def accept_offer(
    offer_id: int,
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Atomically accept a pending offer if unexpired and courier has no active assignment."""
    order = accept_courier_offer(db, courier=courier, offer_id=offer_id)
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post("/offers/{offer_id}/decline")
def decline_offer(
    offer_id: int,
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> dict:
    """Decline a pending offer and requeue the order."""
    return decline_courier_offer(db, courier=courier, offer_id=offer_id)


@router.post("/orders/{order_id}/location", response_model=TrackingOut)
def post_location(
    order_id: int,
    req: LocationUpdateRequest,
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> TrackingOut:
    """Record live courier position tied to active assignment; rejects stale updates."""
    return record_courier_location(db, courier=courier, order_id=order_id, req=req)


@router.post(
    "/orders/{order_id}/pickups/{pickup_id}/items/{item_id}/check",
    response_model=OrderDetailOut,
)
def check_pickup_item(
    order_id: int,
    pickup_id: int,
    item_id: int,
    req: ChecklistItemToggleRequest,
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Check or uncheck an individual item on a shop's pickup checklist."""
    order = toggle_pickup_item_check(
        db,
        courier=courier,
        order_id=order_id,
        pickup_id=pickup_id,
        item_id=item_id,
        is_picked=req.is_picked,
    )
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post(
    "/orders/{order_id}/pickups/{pickup_id}/purchase",
    response_model=OrderDetailOut,
)
def submit_shop_purchase(
    order_id: int,
    pickup_id: int,
    req: RecordPurchaseRequest,
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Record actual shop purchase amount, payment method, and optional receipt scan."""
    order = record_shop_purchase(
        db,
        courier=courier,
        order_id=order_id,
        pickup_id=pickup_id,
        req=req,
    )
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post("/orders/{order_id}/pickups/{pickup_id}/confirm", response_model=OrderDetailOut)
def confirm_pickup(
    order_id: int,
    pickup_id: int,
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Confirm one shop pickup separately; transitions to Out for Delivery after all shops."""
    order = confirm_shop_pickup(db, courier=courier, order_id=order_id, pickup_id=pickup_id)
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post("/orders/{order_id}/otp/verify")
def verify_otp(
    order_id: int,
    req: VerifyOtpRequest,
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> dict:
    """Verify customer OTP on the server with expiry and attempt limits."""
    return verify_delivery_otp(db, courier=courier, order_id=order_id, otp_code=req.otp)


@router.post("/orders/{order_id}/deliver", response_model=OrderDetailOut)
def deliver_order(
    order_id: int,
    courier: User = Depends(require_role(UserRole.COURIER)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Complete delivery only when all pickups and server-verified OTP are present; releases courier."""
    order = complete_delivery(db, courier=courier, order_id=order_id)
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.get("/wallet")
def get_wallet(courier: User = Depends(require_role(UserRole.COURIER)), db: Session = Depends(get_db)):
    from app.services.wallet import summary
    return summary(db, courier.id)
