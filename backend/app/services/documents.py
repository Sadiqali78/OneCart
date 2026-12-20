"""Document scanning, storage, deterministic metadata extraction, and verification."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Order,
    Pickup,
    ScannedDocument,
    ShopPurchase,
    User,
    UserRole,
    utcnow,
)
from app.services.notifications import record_order_event

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_UPLOADS_DIR = _BACKEND_ROOT / "uploads"
_ALLOWED_DOC_TYPES = {"SHOP_RECEIPT", "PICKUP_PROOF", "DELIVERY_POD", "COURIER_KYC", "OTHER"}
_MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def _ensure_uploads_dir() -> Path:
    _UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    return _UPLOADS_DIR


def _extract_receipt_metadata(
    *,
    filename: str,
    content_type: str,
    raw_bytes: bytes,
    doc_type: str,
    notes: str | None,
) -> dict:
    """Extract deterministic scan metadata (checksum, receipt hints, detected total)."""
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    meta: dict = {
        "doc_type": doc_type,
        "sha256": sha256,
        "bytes": len(raw_bytes),
        "content_type": content_type,
    }
    if notes:
        meta["notes"] = notes

    # Attempt lightweight text inspection for text/receipt payloads or embedded ASCII.
    decoded = ""
    if content_type.startswith("text/") or filename.lower().endswith((".txt", ".json", ".csv")):
        decoded = raw_bytes.decode("utf-8", errors="ignore")
    elif raw_bytes:
        decoded = raw_bytes[:4096].decode("latin-1", errors="ignore")

    if decoded:
        amount_matches = re.findall(r"(?:INR|Rs\.?|Total[:\s]*)\s*([0-9]+(?:\.[0-9]{1,2})?)", decoded, re.I)
        if amount_matches:
            meta["detected_amount"] = amount_matches[-1]
        receipt_match = re.search(r"(?:RCPT|INV|BILL|RECEIPT)[-#:\s]*([A-Z0-9-]{3,24})", decoded, re.I)
        if receipt_match:
            meta["detected_receipt_no"] = receipt_match.group(1)

    return meta


def scan_and_store_document(
    db: Session,
    *,
    actor: User,
    filename: str,
    content_type: str,
    raw_bytes: bytes,
    doc_type: str = "SHOP_RECEIPT",
    order_id: int | None = None,
    pickup_id: int | None = None,
    purchase_id: int | None = None,
    notes: str | None = None,
) -> ScannedDocument:
    """Store uploaded scan safely and record extracted metadata."""
    normalized_type = doc_type.strip().upper()
    if normalized_type not in _ALLOWED_DOC_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported doc_type '{doc_type}'",
        )
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded document is empty")
    if len(raw_bytes) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Document exceeds 10 MB limit")

    if purchase_id is not None:
        purchase = db.get(ShopPurchase, purchase_id)
        if purchase is None:
            raise HTTPException(404, "Shop purchase not found")
        if pickup_id is not None and pickup_id != purchase.pickup_id:
            raise HTTPException(400, "Purchase and pickup do not match")
        pickup_id = purchase.pickup_id
    if pickup_id is not None:
        pickup = db.get(Pickup, pickup_id)
        if pickup is None:
            raise HTTPException(404, "Pickup not found")
        if order_id is not None and order_id != pickup.order_id:
            raise HTTPException(400, "Pickup and order do not match")
        order_id = pickup.order_id
    if order_id is not None:
        order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
        if order is None:
            raise HTTPException(404, "Order not found")
        if actor.role == UserRole.CUSTOMER and order.customer_id != actor.id:
            raise HTTPException(403, "You do not own this order")
        if actor.role == UserRole.COURIER and order.courier_id != actor.id:
            raise HTTPException(403, "You are not assigned to this order")
        if actor.role == UserRole.COURIER and order.status not in {"COURIER_ACCEPTED", "OUT_FOR_DELIVERY"}:
            raise HTTPException(409, "Order is not active")
    if normalized_type == "SHOP_RECEIPT" and (pickup_id is None or actor.role == UserRole.CUSTOMER):
        raise HTTPException(400, "Receipt uploads require an assigned pickup")
    digest = hashlib.sha256(raw_bytes).hexdigest()
    existing = db.scalar(select(ScannedDocument).where(ScannedDocument.uploaded_by_user_id == actor.id,
        ScannedDocument.order_id == order_id, ScannedDocument.pickup_id == pickup_id,
        ScannedDocument.doc_type == normalized_type, ScannedDocument.extracted_metadata["sha256"].astext == digest))
    if existing is not None:
        return existing

    safe_ext = Path(filename).suffix[:12]
    safe_name = f"{uuid.uuid4().hex}{safe_ext}"
    uploads_dir = _ensure_uploads_dir()
    target_path = uploads_dir / safe_name
    target_path.write_bytes(raw_bytes)

    metadata = _extract_receipt_metadata(
        filename=filename,
        content_type=content_type,
        raw_bytes=raw_bytes,
        doc_type=normalized_type,
        notes=notes,
    )

    doc = ScannedDocument(
        order_id=order_id,
        pickup_id=pickup_id,
        purchase_id=purchase_id,
        uploaded_by_user_id=actor.id,
        doc_type=normalized_type,
        filename=Path(filename).name[:255] or safe_name,
        content_type=content_type[:120] or "application/octet-stream",
        file_size=len(raw_bytes),
        storage_path=str(target_path),
        ocr_status="EXTRACTED" if "detected_amount" in metadata else "PENDING",
        extracted_metadata=metadata,
    )
    db.add(doc)
    db.flush()

    if order_id is not None:
        record_order_event(
            db,
            order_id=order_id,
            actor_user_id=actor.id,
            event_type="DOCUMENT_SCANNED",
            detail=f"Scanned {normalized_type} document '{doc.filename}' (#{doc.id}).",
        )

    db.commit()
    db.refresh(doc)
    return doc


def get_authorized_document(db: Session, *, actor: User, document_id: int) -> ScannedDocument:
    """Fetch a document after enforcing role and ownership rules."""
    doc = db.get(ScannedDocument, document_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    if actor.role == UserRole.ADMIN:
        return doc
    if doc.uploaded_by_user_id == actor.id:
        return doc
    if doc.order_id is not None:
        order = db.get(Order, doc.order_id)
        if order is not None:
            if actor.role == UserRole.CUSTOMER and order.customer_id == actor.id:
                return doc
            if actor.role == UserRole.COURIER and order.courier_id == actor.id:
                return doc
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted to access this document")


def list_order_documents(db: Session, *, actor: User, order_id: int) -> list[ScannedDocument]:
    """List scanned documents for an order with RBAC checks."""
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
    if actor.role == UserRole.CUSTOMER and order.customer_id != actor.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You do not own this order")
    if actor.role == UserRole.COURIER and order.courier_id != actor.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not assigned to this order")
    return list(
        db.execute(
            select(ScannedDocument)
            .where(ScannedDocument.order_id == order_id)
            .order_by(ScannedDocument.id.desc())
        )
        .scalars()
        .all()
    )


def verify_scanned_document(db: Session, *, admin: User, document_id: int) -> ScannedDocument:
    """Mark a scanned document verified by an operations admin."""
    doc = db.get(ScannedDocument, document_id)
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    if doc.verified_at is None:
        doc.verified_by_admin_id = admin.id
        doc.verified_at = utcnow()
        if doc.order_id is not None:
            record_order_event(
                db,
                order_id=doc.order_id,
                actor_user_id=admin.id,
                event_type="DOCUMENT_VERIFIED",
                detail=f"Admin verified scanned document #{doc.id} ({doc.doc_type}).",
            )
        db.commit()
        db.refresh(doc)
    return doc
