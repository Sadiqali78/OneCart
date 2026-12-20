"""Durable in-app notification endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select, delete, func
from sqlalchemy.dialects.postgresql import insert
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Notification, User, PushDevice, utcnow
from app.schemas import NotificationListOut, NotificationOut
from app.security import get_current_session, get_current_user

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


@router.get("", response_model=NotificationListOut)
def list_notifications(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationListOut:
    """Return durable in-app notifications for the authenticated user."""
    items = list(
        db.execute(
            select(Notification)
            .where(Notification.user_id == user.id)
            .order_by(Notification.id.desc())
            .limit(50)
        )
        .scalars()
        .all()
    )
    unread_count = db.scalar(select(func.count()).select_from(Notification).where(Notification.user_id == user.id, Notification.is_read.is_(False))) or 0
    return NotificationListOut(
        unread_count=unread_count,
        items=[
            NotificationOut(
                id=n.id,
                order_id=n.order_id,
                event_type=n.event_type,
                title=n.title,
                body=n.body,
                is_read=n.is_read,
                created_at=n.created_at,
            )
            for n in items
        ],
    )


@router.post("/{notification_id}/read", response_model=NotificationOut)
def mark_notification_read(
    notification_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationOut:
    """Mark one notification read for its owner."""
    note = db.get(Notification, notification_id)
    if note is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found")
    if note.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Notification belongs to another user")
    note.is_read = True
    db.commit()
    return NotificationOut(
        id=note.id,
        order_id=note.order_id,
        event_type=note.event_type,
        title=note.title,
        body=note.body,
        is_read=note.is_read,
        created_at=note.created_at,
    )


class PushRegistration(BaseModel):
    token: str = Field(min_length=10, max_length=512)
    device_id: str | None = Field(default=None, max_length=128)


@router.put("/devices")
def register_device(
    req: PushRegistration,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sess = get_current_session(request)
    sid = sess.id if sess else None
    stmt = insert(PushDevice).values(
        token=req.token,
        user_id=user.id,
        session_id=sid,
        device_id=req.device_id or (sess.device_id if sess else None),
        updated_at=utcnow(),
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=[PushDevice.token],
            set_={
                "user_id": user.id,
                "session_id": sid,
                "device_id": req.device_id or (sess.device_id if sess else None),
                "updated_at": utcnow(),
            },
        )
    )
    db.commit()
    return {"registered": True}


@router.delete("/devices")
def remove_device(req: PushRegistration, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    db.execute(delete(PushDevice).where(PushDevice.token == req.token, PushDevice.user_id == user.id))
    db.commit()
    return {"registered": False}
