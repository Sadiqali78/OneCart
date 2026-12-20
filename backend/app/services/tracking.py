"""Live courier tracking service bound to active assignments and monotonic updates."""

from __future__ import annotations

from datetime import timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CourierLocation,
    CourierOffer,
    CourierOfferStatus,
    Order,
    OrderStatus,
    User,
    utcnow,
)
from app.schemas import LocationUpdateRequest, TrackingOut


def record_courier_location(
    db: Session,
    *,
    courier: User,
    order_id: int,
    req: LocationUpdateRequest,
) -> TrackingOut:
    """Persist courier position only for active assignment and reject stale updates."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.courier_id != courier.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not the assigned courier for this order",
        )
    if order.status not in {OrderStatus.COURIER_ACCEPTED, OrderStatus.OUT_FOR_DELIVERY}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Location tracking is inactive when order is {order.status}",
        )

    active_assignment = db.scalar(
        select(CourierOffer).where(
            CourierOffer.order_id == order.id,
            CourierOffer.courier_id == courier.id,
            CourierOffer.status == CourierOfferStatus.ACCEPTED,
        )
    )
    if active_assignment is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No active assignment found")

    if req.assignment_id is not None and req.assignment_id != active_assignment.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Location update references an inactive or mismatched assignment",
        )

    recorded_at = req.recorded_at
    if recorded_at.tzinfo is None:
        recorded_at = recorded_at.replace(tzinfo=timezone.utc)
    else:
        recorded_at = recorded_at.astimezone(timezone.utc)

    if req.seq <= order.last_location_seq:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Stale location sequence {req.seq} <= {order.last_location_seq}",
        )
    if order.last_location_recorded_at is not None and recorded_at < order.last_location_recorded_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stale location timestamp rejected",
        )

    server_now = utcnow()
    loc = CourierLocation(
        order_id=order.id,
        assignment_id=active_assignment.id,
        courier_id=courier.id,
        lat=req.lat,
        lng=req.lng,
        seq=req.seq,
        recorded_at=recorded_at,
        server_received_at=server_now,
    )
    db.add(loc)

    order.last_lat = req.lat
    order.last_lng = req.lng
    order.last_location_at = server_now
    order.last_location_seq = req.seq
    order.last_location_recorded_at = recorded_at
    db.commit()

    return TrackingOut(
        active=True,
        last_lat=order.last_lat,
        last_lng=order.last_lng,
        last_location_at=order.last_location_at,
        last_location_seq=order.last_location_seq,
        courier_id=order.courier_id,
        courier_name=courier.full_name,
    )
