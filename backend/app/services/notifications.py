"""Durable deduplicated multi-channel notifications (In-App, Push, SMS, WhatsApp) and order audit events."""

from __future__ import annotations

import logging
import os
import httpx
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Notification, NotificationDeliveryLog, OrderEvent, User, UserRole, PushDevice

logger = logging.getLogger("onecart.notifications")

DEFAULT_CHANNELS = ("IN_APP", "PUSH", "SMS", "WHATSAPP")


def create_notification(
    db: Session,
    *,
    user_id: int,
    order_id: int | None,
    event_type: str,
    dedup_key: str,
    title: str,
    body: str,
    channels: tuple[str, ...] = DEFAULT_CHANNELS,
) -> Notification:
    """Create a durable notification idempotently and log SMS/Push/WhatsApp dispatches."""
    existing = db.scalar(select(Notification).where(Notification.dedup_key == dedup_key))
    if existing is not None:
        return existing

    note = Notification(
        user_id=user_id,
        order_id=order_id,
        event_type=event_type,
        dedup_key=dedup_key,
        title=title,
        body=body,
    )
    db.add(note)
    db.flush()

    user = db.get(User, user_id)
    for channel in channels:
        if channel in {"SMS", "WHATSAPP"}:
            recipient = (user.phone if user and user.phone else None) or (user.email if user else f"user:{user_id}")
        elif channel == "PUSH":
            recipient = f"fcm:user_{user_id}"
        else:
            recipient = user.email if user else f"user:{user_id}"

        provider_ref = f"{channel.lower()}_{uuid.uuid4().hex[:12]}"
        preview = f"{title}: {body}"[:290]
        db.add(
            NotificationDeliveryLog(
                notification_id=note.id,
                user_id=user_id,
                order_id=order_id,
                channel=channel,
                recipient=recipient,
                status="DELIVERED" if channel == "IN_APP" else ("QUEUED" if channel == "PUSH" and (os.getenv("PUSH_GATEWAY_URL") or os.getenv("FIREBASE_PROJECT_ID")) else "UNCONFIGURED"),
                provider_ref=provider_ref,
                payload_preview=preview,
            )
        )
        logger.debug("Recorded %s notification %s", channel, provider_ref)

    return note


def record_order_event(
    db: Session,
    *,
    order_id: int,
    event_type: str,
    detail: str,
    actor_user_id: int | None = None,
) -> OrderEvent:
    """Append an auditable order timeline/exception event."""
    evt = OrderEvent(
        order_id=order_id,
        actor_user_id=actor_user_id,
        event_type=event_type,
        detail=detail,
    )
    db.add(evt)
    db.flush()
    if event_type in {"PAYMENT_VERIFIED", "OFFER_CREATED", "OFFER_DECLINED", "OFFER_EXPIRED", "COURIER_ACCEPTED", "PICKUP_COMPLETED", "OUT_FOR_DELIVERY", "ORDER_DELIVERED", "SHOP_PURCHASE_RECORDED", "PURCHASE_APPROVED", "REFUND_PROCESSED"}:
        for admin in db.scalars(select(User).where(User.role == UserRole.ADMIN)):
            create_notification(db, user_id=admin.id, order_id=order_id, event_type=event_type,
                dedup_key=f"admin_event:{evt.id}:{admin.id}", title=event_type.replace("_", " ").title(), body=detail[:300], channels=("IN_APP",))
    return evt


def dispatch_push(db: Session) -> None:
    url = os.getenv("PUSH_GATEWAY_URL", "").strip()
    if not url and not os.getenv("FIREBASE_PROJECT_ID"):
        return
    rows = db.scalars(select(NotificationDeliveryLog).where(NotificationDeliveryLog.channel == "PUSH", NotificationDeliveryLog.status == "QUEUED", NotificationDeliveryLog.user_id.in_(select(PushDevice.user_id))).limit(20).with_for_update(skip_locked=True)).all()
    for row in rows:
        tokens = list(db.scalars(select(PushDevice.token).where(PushDevice.user_id == row.user_id)))
        if not tokens:
            continue
        try:
            if url:
                response = httpx.post(url, headers={"Authorization": f"Bearer {os.getenv('PUSH_GATEWAY_TOKEN', '')}", "Idempotency-Key": row.provider_ref},
                    json={"user_id": row.user_id, "tokens": tokens, "order_id": row.order_id, "title": row.notification.title, "body": row.notification.body}, timeout=5)
                response.raise_for_status()
            else:
                from firebase_admin import messaging
                from app.services.identity import firebase_app
                for start in range(0, len(tokens), 500):
                    batch = tokens[start:start + 500]
                    result = messaging.send_each_for_multicast(messaging.MulticastMessage(
                        tokens=batch, notification=messaging.Notification(title=row.notification.title, body=row.notification.body),
                        data={"order_id": str(row.order_id or ""), "notification_id": str(row.notification_id)},
                        android=messaging.AndroidConfig(priority="high")), app=firebase_app())
                    retry = False
                    for token, response in zip(batch, result.responses):
                        if isinstance(response.exception, messaging.UnregisteredError):
                            from sqlalchemy import delete
                            db.execute(delete(PushDevice).where(PushDevice.token == token, PushDevice.user_id == row.user_id))
                        elif not response.success:
                            retry = True
                    if retry:
                        raise RuntimeError("Some devices need a push retry")
            row.status = "SENT"
        except Exception:
            logger.warning("Push delivery %s deferred; retrying on the next worker cycle", row.id)
            row.status = "QUEUED"
    db.commit()

