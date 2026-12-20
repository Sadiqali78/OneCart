"""Document scanning, retrieval, and download endpoints."""

from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User, UserRole
from app.schemas import ScannedDocumentOut
from app.security import get_current_user, require_role
from app.services.documents import (
    get_authorized_document,
    list_order_documents,
    scan_and_store_document,
)
from app.services.serializers import serialize_document

router = APIRouter(prefix="/api/v1", tags=["documents"])


@router.post("/documents/scan", response_model=ScannedDocumentOut, status_code=status.HTTP_201_CREATED)
async def scan_document(
    file: UploadFile = File(...),
    doc_type: str = Form(default="SHOP_RECEIPT"),
    order_id: int | None = Form(default=None),
    pickup_id: int | None = Form(default=None),
    purchase_id: int | None = Form(default=None),
    notes: str | None = Form(default=None),
    actor: User = Depends(require_role(UserRole.COURIER, UserRole.ADMIN, UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> ScannedDocumentOut:
    """Upload and scan a receipt, pickup proof, delivery POD, or KYC document."""
    raw = await file.read(10 * 1024 * 1024 + 1)
    doc = scan_and_store_document(
        db,
        actor=actor,
        filename=file.filename or "scan.bin",
        content_type=file.content_type or "application/octet-stream",
        raw_bytes=raw,
        doc_type=doc_type,
        order_id=order_id,
        pickup_id=pickup_id,
        purchase_id=purchase_id,
        notes=notes,
    )
    return serialize_document(doc)


@router.get("/orders/{order_id}/documents", response_model=list[ScannedDocumentOut])
def get_order_documents(
    order_id: int,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ScannedDocumentOut]:
    """List scanned documents attached to an order."""
    docs = list_order_documents(db, actor=actor, order_id=order_id)
    return [serialize_document(d, customer_safe=actor.role == UserRole.CUSTOMER) for d in docs if actor.role != UserRole.CUSTOMER or d.doc_type == "SHOP_RECEIPT"]


@router.get("/documents/{document_id}", response_model=ScannedDocumentOut)
def get_document_metadata(
    document_id: int,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScannedDocumentOut:
    """Return metadata for a scanned document."""
    doc = get_authorized_document(db, actor=actor, document_id=document_id)
    if actor.role == UserRole.CUSTOMER and doc.doc_type != "SHOP_RECEIPT" and doc.uploaded_by_user_id != actor.id:
        raise HTTPException(403, "Document is private")
    return serialize_document(doc, customer_safe=actor.role == UserRole.CUSTOMER)


@router.get("/documents/{document_id}/download")
def download_document(
    document_id: int,
    actor: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Download the stored scanned document binary."""
    doc = get_authorized_document(db, actor=actor, document_id=document_id)
    if actor.role == UserRole.CUSTOMER and doc.uploaded_by_user_id != actor.id:
        raise HTTPException(403, "Use the customer-safe receipt summary")
    path = Path(doc.storage_path)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Stored file not found")
    return FileResponse(path=path, media_type=doc.content_type, filename=doc.filename)
