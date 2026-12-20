"""PostgreSQL-backed durable dispatch queue and atomic courier offer lifecycle."""

from __future__ import annotations

from datetime import timedelta

from fastapi import HTTPException, status
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    CourierOffer,
    CourierOfferStatus,
    DispatchJob,
    DispatchJobStatus,
    Order,
    OrderStatus,
    User,
    UserRole,
    utcnow,
)
from app.services.notifications import create_notification, record_order_event
from app.services.orders import get_order_for_view


def expire_stale_offers(db: Session) -> int:
    """Expire timed-out PENDING offers and requeue their dispatch jobs atomically."""
    now = utcnow()
    expired_offers = list(
        db.execute(
            select(CourierOffer)
            .where(
                CourierOffer.status == CourierOfferStatus.PENDING,
                CourierOffer.expires_at <= now,
            )
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )
    count = 0
    for offer in expired_offers:
        order = db.scalar(select(Order).where(Order.id == offer.order_id).with_for_update())
        job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == offer.order_id).with_for_update())
        offer.status = CourierOfferStatus.EXPIRED
        offer.responded_at = now
        if order is not None and order.status == OrderStatus.AWAITING_COURIER_ACCEPTANCE:
            order.status = OrderStatus.FINDING_COURIER
            order.courier_id = None
        cooldown = 0
        if job is not None:
            job.status = DispatchJobStatus.QUEUED
            cooldown = min(60, 10 * max(1, job.attempt_count))
            job.next_run_at = now + timedelta(seconds=cooldown)
        detail = (
            f"Offer #{offer.id} to courier #{offer.courier_id} expired; order requeued (retry in {cooldown}s)."
            if job is not None
            else f"Offer #{offer.id} to courier #{offer.courier_id} expired; order requeued."
        )
        record_order_event(
            db,
            order_id=offer.order_id,
            event_type="OFFER_EXPIRED",
            detail=detail,
        )
        if job is not None and job.attempt_count >= 3:
            record_order_event(
                db,
                order_id=offer.order_id,
                event_type="ADMIN_ACTION_NEEDED",
                detail=(
                    f"Order #{offer.order_id} has expired {job.attempt_count} dispatch attempts; "
                    "manual courier assignment recommended."
                ),
            )
        count += 1

    if count:
        db.commit()
    return count


def _find_eligible_courier(db: Session, order_id: int) -> User | None:
    """Find one available courier without any PENDING/ACCEPTED offer."""
    busy_subq = exists().where(
        CourierOffer.courier_id == User.id,
        CourierOffer.status.in_([CourierOfferStatus.PENDING, CourierOfferStatus.ACCEPTED]),
    )
    candidates = list(
        db.execute(
            select(User)
            .where(
                User.role == UserRole.COURIER,
                User.is_available.is_(True),
                ~busy_subq,
            )
            .order_by(User.last_assigned_at.asc().nulls_first(), User.id.asc())
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )
    if not candidates:
        return None

    # Prefer a courier who has not previously declined this order.
    declined_ids = set(
        db.execute(
            select(CourierOffer.courier_id).where(
                CourierOffer.order_id == order_id,
                CourierOffer.status == CourierOfferStatus.DECLINED,
            )
        )
        .scalars()
        .all()
    )
    for c in candidates:
        if c.id not in declined_ids:
            return c
    return candidates[0]


def release_closed_order_offers(db: Session) -> int:
    """Release assignments retained by historical cancellation/refund flows."""
    offers = list(db.scalars(select(CourierOffer).join(Order).where(
        CourierOffer.status.in_([CourierOfferStatus.PENDING, CourierOfferStatus.ACCEPTED]),
        Order.status.in_([OrderStatus.CANCELLED, OrderStatus.REFUND_PENDING, OrderStatus.REFUNDED, OrderStatus.DELIVERED]),
    ).with_for_update(of=CourierOffer, skip_locked=True)))
    for offer in offers:
        order = db.get(Order, offer.order_id)
        offer.status = CourierOfferStatus.COMPLETED if order.status == OrderStatus.DELIVERED else CourierOfferStatus.CANCELLED
        offer.completed_at = utcnow()
        job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == order.id))
        if job and order.status != OrderStatus.DELIVERED:
            job.status = DispatchJobStatus.CANCELLED
        record_order_event(db, order_id=order.id, event_type="STALE_ASSIGNMENT_RELEASED",
                           detail=f"Released offer #{offer.id} because order is {order.status}.")
    if offers:
        db.commit()
    return len(offers)


def run_dispatch_cycle(db: Session) -> dict:
    """Expire timed-out offers, then offer oldest queued paid order to one free courier."""
    settings = get_settings()
    release_closed_order_offers(db)
    expired_count = expire_stale_offers(db)
    offered_count = 0
    now = utcnow()

    queued_jobs = list(
        db.execute(
            select(DispatchJob)
            .join(Order, Order.id == DispatchJob.order_id)
            .where(
                DispatchJob.status == DispatchJobStatus.QUEUED,
                DispatchJob.attempt_count < 5,
                DispatchJob.next_run_at <= now,
                Order.status == OrderStatus.FINDING_COURIER,
            )
            .order_by(
                DispatchJob.attempt_count.asc(),
                DispatchJob.next_run_at.asc(),
                Order.paid_at.asc().nulls_last(),
                DispatchJob.id.asc(),
            )
            .with_for_update(of=DispatchJob, skip_locked=True)
        )
        .scalars()
        .all()
    )

    for job in queued_jobs:
        order = db.scalar(select(Order).where(Order.id == job.order_id).with_for_update())
        if order is None or order.status != OrderStatus.FINDING_COURIER:
            continue

        existing_open = db.scalar(
            select(CourierOffer).where(
                CourierOffer.order_id == order.id,
                CourierOffer.status.in_([CourierOfferStatus.PENDING, CourierOfferStatus.ACCEPTED]),
            )
        )
        if existing_open is not None:
            continue

        courier = _find_eligible_courier(db, order.id)
        if courier is None:
            # Keep remaining queued jobs untouched until a courier becomes free.
            break

        expires_at = now + timedelta(seconds=settings.dispatch_offer_ttl_seconds)
        offer = CourierOffer(
            order_id=order.id,
            courier_id=courier.id,
            status=CourierOfferStatus.PENDING,
            offered_at=now,
            expires_at=expires_at,
        )
        db.add(offer)
        db.flush()

        job.status = DispatchJobStatus.OFFERED
        job.attempt_count += 1
        order.status = OrderStatus.AWAITING_COURIER_ACCEPTANCE

        create_notification(
            db,
            user_id=courier.id,
            order_id=order.id,
            event_type="COURIER_OFFER",
            dedup_key=f"offer:{offer.id}",
            title=f"New Delivery Offer — Order #{order.id}",
            body=f"Delivery to PIN {order.delivery_pin}. Accept before {expires_at.strftime('%H:%M:%S UTC')}.",
        )
        record_order_event(
            db,
            order_id=order.id,
            event_type="OFFER_CREATED",
            detail=f"Offer #{offer.id} sent to {courier.full_name} (expires in {settings.dispatch_offer_ttl_seconds}s).",
        )
        offered_count += 1

    db.commit()
    return {"expired": expired_count, "offered": offered_count}


def accept_courier_offer(db: Session, *, courier: User, offer_id: int) -> Order:
    """Atomically accept a pending offer before expiry and bind the courier to the order."""
    offer = db.scalar(select(CourierOffer).where(CourierOffer.id == offer_id).with_for_update())
    if offer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offer not found")
    if offer.courier_id != courier.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This offer belongs to another courier")

    if offer.status == CourierOfferStatus.ACCEPTED:
        return get_order_for_view(db, offer.order_id)

    order = db.scalar(select(Order).where(Order.id == offer.order_id).with_for_update())
    job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == offer.order_id).with_for_update())

    if offer.status != CourierOfferStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot accept offer in status {offer.status}",
        )

    now = utcnow()
    if offer.expires_at <= now:
        offer.status = CourierOfferStatus.EXPIRED
        offer.responded_at = now
        if order is not None and order.status == OrderStatus.AWAITING_COURIER_ACCEPTANCE:
            order.status = OrderStatus.FINDING_COURIER
            order.courier_id = None
        if job is not None:
            job.status = DispatchJobStatus.QUEUED
            job.next_run_at = now
        record_order_event(
            db,
            order_id=offer.order_id,
            actor_user_id=courier.id,
            event_type="OFFER_EXPIRED",
            detail=f"Courier #{courier.id} attempted to accept expired offer #{offer.id}; order requeued.",
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Offer has expired and was requeued")

    other_active = db.scalar(
        select(CourierOffer).where(
            CourierOffer.courier_id == courier.id,
            CourierOffer.id != offer.id,
            CourierOffer.status == CourierOfferStatus.ACCEPTED,
        )
    )
    if other_active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already have an active delivery assignment",
        )

    offer.status = CourierOfferStatus.ACCEPTED
    offer.responded_at = now
    courier.last_assigned_at = now

    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    order.status = OrderStatus.COURIER_ACCEPTED
    order.courier_id = courier.id
    order.accepted_at = now

    if job is not None:
        job.status = DispatchJobStatus.COMPLETED

    create_notification(
        db,
        user_id=order.customer_id,
        order_id=order.id,
        event_type="COURIER_ACCEPTED",
        dedup_key=f"courier_accepted:{order.id}:{offer.id}",
        title=f"Courier Assigned — Order #{order.id}",
        body=f"{courier.full_name} accepted your delivery and is heading to the shops.",
    )
    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=courier.id,
        event_type="COURIER_ACCEPTED",
        detail=f"{courier.full_name} accepted offer #{offer.id}.",
    )
    db.commit()
    return get_order_for_view(db, order.id)


def decline_courier_offer(db: Session, *, courier: User, offer_id: int) -> dict:
    """Decline a pending offer and requeue the order for dispatch."""
    settings = get_settings()
    offer = db.scalar(select(CourierOffer).where(CourierOffer.id == offer_id).with_for_update())
    if offer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offer not found")
    if offer.courier_id != courier.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This offer belongs to another courier")

    if offer.status == CourierOfferStatus.DECLINED:
        return {"status": "declined", "order_id": offer.order_id}
    if offer.status != CourierOfferStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot decline offer in status {offer.status}",
        )

    now = utcnow()
    order = db.scalar(select(Order).where(Order.id == offer.order_id).with_for_update())
    job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == offer.order_id).with_for_update())

    offer.status = CourierOfferStatus.DECLINED
    offer.responded_at = now
    if order is not None and order.status == OrderStatus.AWAITING_COURIER_ACCEPTANCE:
        order.status = OrderStatus.FINDING_COURIER
        order.courier_id = None

    # Check if another courier is immediately available to avoid unnecessary wait.
    other_courier = _find_eligible_courier(db, offer.order_id)
    has_other = other_courier is not None and other_courier.id != courier.id
    if job is not None:
        job.status = DispatchJobStatus.QUEUED
        job.next_run_at = (
            now if has_other else now + timedelta(seconds=settings.dispatch_decline_cooldown_seconds)
        )

    record_order_event(
        db,
        order_id=offer.order_id,
        actor_user_id=courier.id,
        event_type="OFFER_DECLINED",
        detail=f"{courier.full_name} declined offer #{offer.id}; order requeued.",
    )
    db.commit()
    return {"status": "declined", "order_id": offer.order_id}


def requeue_order_dispatch(db: Session, *, admin: User, order_id: int) -> Order:
    """Admin action to cancel a pending offer and requeue dispatch immediately."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if order.status not in {OrderStatus.FINDING_COURIER, OrderStatus.AWAITING_COURIER_ACCEPTANCE}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Order #{order_id} in status {order.status} cannot be requeued",
        )

    now = utcnow()
    pending_offers = list(
        db.execute(
            select(CourierOffer)
            .where(
                CourierOffer.order_id == order.id,
                CourierOffer.status == CourierOfferStatus.PENDING,
            )
            .with_for_update()
        )
        .scalars()
        .all()
    )
    for offer in pending_offers:
        offer.status = CourierOfferStatus.EXPIRED
        offer.responded_at = now

    order.status = OrderStatus.FINDING_COURIER
    order.courier_id = None

    job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == order.id).with_for_update())
    if job is None:
        db.add(
            DispatchJob(
                order_id=order.id,
                status=DispatchJobStatus.QUEUED,
                attempt_count=0,
                next_run_at=now,
            )
        )
    else:
        job.status = DispatchJobStatus.QUEUED
        job.next_run_at = now

    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=admin.id,
        event_type="ADMIN_REQUEUED",
        detail=f"Admin {admin.full_name} requeued order for dispatch.",
    )
    db.commit()
    return get_order_for_view(db, order.id)


def assign_order_to_courier(
    db: Session,
    *,
    admin: User,
    order_id: int,
    courier_id: int,
    force: bool = False,
    auto_accept: bool = False,
) -> Order:
    """Admin action to send an offer to or directly assign a specific courier."""
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

    allowed_statuses = {OrderStatus.FINDING_COURIER, OrderStatus.AWAITING_COURIER_ACCEPTANCE}
    if force:
        allowed_statuses.add(OrderStatus.COURIER_ACCEPTED)
    if order.status not in allowed_statuses:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Order #{order_id} in status {order.status} cannot be assigned",
        )

    courier = db.scalar(
        select(User)
        .where(User.id == courier_id, User.role == UserRole.COURIER)
        .with_for_update()
    )
    if courier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Courier not found")

    now = utcnow()

    other_active = db.scalar(
        select(CourierOffer)
        .where(
            CourierOffer.courier_id == courier.id,
            CourierOffer.order_id != order.id,
            CourierOffer.status.in_([CourierOfferStatus.PENDING, CourierOfferStatus.ACCEPTED]),
        )
        .with_for_update()
    )
    if other_active is not None:
        if not force:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"{courier.full_name} is currently on Order #{other_active.order_id}.",
            )
        other_order = db.scalar(
            select(Order).where(Order.id == other_active.order_id).with_for_update()
        )
        if other_order is not None and other_order.status in {
            OrderStatus.OUT_FOR_DELIVERY,
            OrderStatus.DELIVERED,
        }:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"{courier.full_name} is currently {other_order.status} on "
                    f"Order #{other_order.id} and cannot be reassigned."
                ),
            )
        other_active.status = CourierOfferStatus.CANCELLED
        other_active.responded_at = now
        other_active.completed_at = now
        if other_order is not None and other_order.status in {
            OrderStatus.AWAITING_COURIER_ACCEPTANCE,
            OrderStatus.COURIER_ACCEPTED,
        }:
            other_order.status = OrderStatus.FINDING_COURIER
            other_order.courier_id = None
            other_job = db.scalar(
                select(DispatchJob).where(DispatchJob.order_id == other_order.id).with_for_update()
            )
            if other_job is not None:
                other_job.status = DispatchJobStatus.QUEUED
                other_job.next_run_at = now
            record_order_event(
                db,
                order_id=other_order.id,
                actor_user_id=admin.id,
                event_type="ADMIN_REASSIGNED_AWAY",
                detail=(
                    f"Admin {admin.full_name} reassigned {courier.full_name} to Order #{order.id}; "
                    "order returned to dispatch queue."
                ),
            )

    if not courier.is_available and not force:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{courier.full_name} is currently offline.",
        )

    existing_statuses = [CourierOfferStatus.PENDING]
    if force:
        existing_statuses.append(CourierOfferStatus.ACCEPTED)
    existing_offers = list(
        db.execute(
            select(CourierOffer)
            .where(
                CourierOffer.order_id == order.id,
                CourierOffer.status.in_(existing_statuses),
            )
            .with_for_update()
        )
        .scalars()
        .all()
    )
    for old_offer in existing_offers:
        old_offer.status = CourierOfferStatus.CANCELLED
        old_offer.responded_at = now
        old_offer.completed_at = now

    # Flush cancelled offers before inserting new active/pending offer to satisfy partial unique indexes.
    db.flush()

    job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == order.id).with_for_update())
    if job is None:
        job = DispatchJob(
            order_id=order.id,
            status=DispatchJobStatus.QUEUED,
            attempt_count=0,
            next_run_at=now,
        )
        db.add(job)
        db.flush()

    expires_at = now + timedelta(seconds=120)
    if auto_accept:
        offer = CourierOffer(
            order_id=order.id,
            courier_id=courier.id,
            status=CourierOfferStatus.ACCEPTED,
            offered_at=now,
            expires_at=expires_at,
            responded_at=now,
        )
        db.add(offer)
        db.flush()

        order.status = OrderStatus.COURIER_ACCEPTED
        order.courier_id = courier.id
        order.accepted_at = now
        courier.last_assigned_at = now
        job.status = DispatchJobStatus.COMPLETED
        job.attempt_count += 1

        create_notification(
            db,
            user_id=courier.id,
            order_id=order.id,
            event_type="COURIER_ASSIGNED",
            dedup_key=f"assigned:{offer.id}",
            title=f"Order #{order.id} Assigned to You",
            body=f"Admin assigned Order #{order.id} (PIN {order.delivery_pin}) to you. Proceed to pickup.",
        )
        create_notification(
            db,
            user_id=order.customer_id,
            order_id=order.id,
            event_type="COURIER_ACCEPTED",
            dedup_key=f"courier_accepted:{order.id}:{offer.id}",
            title=f"Courier Assigned — Order #{order.id}",
            body=f"{courier.full_name} has been assigned to your delivery and is heading to the shops.",
        )
        detail = (
            f"Admin {admin.full_name} directly assigned {courier.full_name} "
            f"(offer #{offer.id}, auto-accepted)."
        )
    else:
        offer = CourierOffer(
            order_id=order.id,
            courier_id=courier.id,
            status=CourierOfferStatus.PENDING,
            offered_at=now,
            expires_at=expires_at,
        )
        db.add(offer)
        db.flush()

        order.status = OrderStatus.AWAITING_COURIER_ACCEPTANCE
        order.courier_id = None
        job.status = DispatchJobStatus.OFFERED
        job.attempt_count += 1
        job.next_run_at = now

        create_notification(
            db,
            user_id=courier.id,
            order_id=order.id,
            event_type="COURIER_OFFER",
            dedup_key=f"offer:{offer.id}",
            title=f"New Delivery Offer — Order #{order.id}",
            body=f"Admin sent Order #{order.id} (PIN {order.delivery_pin}). Accept before {expires_at.strftime('%H:%M:%S UTC')}.",
        )
        create_notification(
            db,
            user_id=order.customer_id,
            order_id=order.id,
            event_type="ADMIN_DISPATCHED",
            dedup_key=f"admin_dispatched:{order.id}:{offer.id}",
            title=f"Dispatching Courier — Order #{order.id}",
            body=f"A delivery offer has been sent to {courier.full_name}.",
        )
        detail = (
            f"Admin {admin.full_name} sent offer #{offer.id} to {courier.full_name} "
            "(expires in 120s)."
        )

    record_order_event(
        db,
        order_id=order.id,
        actor_user_id=admin.id,
        event_type="ADMIN_ASSIGNED_COURIER",
        detail=detail,
    )
    db.commit()
    return get_order_for_view(db, order.id)
