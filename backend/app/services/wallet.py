"""Audited, idempotent courier wallet transactions."""
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Order, ShopPurchase, User, UserRole, WalletEntry, utcnow
from app.services.notifications import create_notification, record_order_event


def credit(db: Session, *, courier_id: int, order_id: int | None, kind: str, amount_paise: int,
           source_key: str, reason: str, purchase_id: int | None = None, status: str = "PENDING", actor_id: int | None = None):
    existing = db.scalar(select(WalletEntry).where(WalletEntry.source_key == source_key))
    if existing:
        return existing
    entry = WalletEntry(courier_id=courier_id, order_id=order_id, purchase_id=purchase_id, kind=kind,
                        amount_paise=amount_paise, status=status, source_key=source_key, reason=reason, actor_user_id=actor_id)
    db.add(entry)
    db.flush()
    create_notification(db, user_id=courier_id, order_id=order_id, event_type="WALLET_CREDIT", dedup_key=f"wallet:{entry.id}",
                        title="Wallet transaction recorded", body=f"{kind.replace('_', ' ').title()}: INR {Decimal(amount_paise)/100:.2f} ({status}).")
    return entry


def serialize_entry(entry: WalletEntry) -> dict:
    return {column.name: getattr(entry, column.name) for column in WalletEntry.__table__.columns if column.name != "source_key"}


def summary(db: Session, courier_id: int | None = None) -> dict:
    stmt = select(WalletEntry).order_by(WalletEntry.id.desc())
    if courier_id is not None:
        stmt = stmt.where(WalletEntry.courier_id == courier_id)
    entries = list(db.scalars(stmt))
    return {"pending_paise": sum(e.amount_paise for e in entries if e.status == "PENDING"),
            "held_paise": sum(e.amount_paise for e in entries if e.status == "HELD"),
            "settled_paise": sum(e.amount_paise for e in entries if e.status == "SETTLED"),
            "transactions": [serialize_entry(e) for e in entries]}


def approve_purchase(db: Session, purchase_id: int, admin: User):
    purchase = db.get(ShopPurchase, purchase_id)
    if purchase is None:
        raise HTTPException(404, "Purchase not found")
    order = db.scalar(select(Order).where(Order.id == purchase.order_id).with_for_update())
    if purchase.status != "APPROVAL_REQUIRED":
        if purchase.status == "VERIFIED":
            return purchase
        raise HTTPException(409, "Purchase does not require approval")
    purchase.status = "VERIFIED"
    entry = db.scalar(select(WalletEntry).where(WalletEntry.purchase_id == purchase.id, WalletEntry.kind == "PURCHASE_REIMBURSEMENT").with_for_update())
    if entry and entry.status == "HELD":
        entry.status = "PENDING"
    detail = ("Shop price reviewed. The actual amount will appear in your final bill after collection."
              if order.pricing_mode == "AFTER_COLLECTION" else
              "The purchase variance has been approved by operations. Your verified payment remains the same.")
    record_order_event(db, order_id=order.id, actor_user_id=admin.id, event_type="PURCHASE_APPROVED", detail=detail)
    create_notification(db, user_id=order.customer_id, order_id=order.id, event_type="PURCHASE_APPROVED", dedup_key=f"purchase_approved:{purchase.id}", title="Purchase reviewed", body=detail)
    db.commit()
    return purchase


def settle(db: Session, entry_id: int, admin: User) -> dict:
    entry = db.scalar(select(WalletEntry).where(WalletEntry.id == entry_id).with_for_update())
    if not entry:
        raise HTTPException(404, "Wallet transaction not found")
    if entry.status == "HELD":
        raise HTTPException(409, "Resolve purchase approval before settling")
    if entry.status == "PENDING":
        entry.status = "SETTLED"
        entry.settled_at = utcnow()
        entry.settled_by_user_id = admin.id
        create_notification(db, user_id=entry.courier_id, order_id=entry.order_id, event_type="WALLET_SETTLED", dedup_key=f"wallet_settled:{entry.id}", title="Wallet settlement recorded", body=f"INR {Decimal(entry.amount_paise)/100:.2f} marked settled by operations.")
        db.commit()
    return serialize_entry(entry)
