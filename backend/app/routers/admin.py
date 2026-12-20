"""Admin monitoring, pricing, refunds, purchases, settlements, reporting, and dispatch diagnostics."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.models import (
    AccountStatus,
    AuthAuditLog,
    CourierOffer,
    CourierOfferStatus,
    NotificationDeliveryLog,
    Order,
    OrderEvent,
    OrderItem,
    OrderStatus,
    PaymentStatus,
    Pickup,
    Refund,
    Settlement,
    ShopInventory,
    ShopPurchase,
    User,
    UserRole,
)
from app.schemas import (
    AuthAuditLogOut,
    ProvisionCourierRequest,
    UpdateAccountStatusRequest,
    UpdateUserRoleRequest,
    UserSummary,
    WalletAdjustmentRequest,
    AdminCourierOut,
    AdminOverviewOut,
    AssignCourierRequest,
    CancelOrderRequest,
    CourierAvailabilityRequest,
    NotificationDeliveryLogOut,
    OrderDetailOut,
    OrderEventOut,
    PricingConfigOut,
    PricingConfigUpdateRequest,
    ProcessRefundRequest,
    ReconcilePaymentRequest,
    RefundOut,
    ReportsSummaryOut,
    ScannedDocumentOut,
    SettlementOut,
    ShopPurchaseOut,
)
from app.security import require_role
from app.services.dispatch import assign_order_to_courier, requeue_order_dispatch, run_dispatch_cycle
from app.services.documents import verify_scanned_document
from app.services.orders import get_order_for_view, reconcile_pending_payment
from app.services.pricing import get_active_pricing_config, update_pricing_config
from app.services.refunds import cancel_order, process_refund
from app.services.reporting import build_reports_summary, mark_settlement_settled
from app.services.serializers import (
    serialize_document,
    serialize_order,
    serialize_purchase,
    serialize_refund,
    serialize_settlement,
)

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.get("/overview", response_model=AdminOverviewOut)
def admin_overview(
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> AdminOverviewOut:
    """Return operational KPIs, full order queue, courier fleet states, and recent events."""
    orders = list(
        db.execute(
            select(Order)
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

    couriers = list(
        db.execute(
            select(User).where(User.role == UserRole.COURIER).order_by(User.id.asc())
        )
        .scalars()
        .all()
    )
    open_offers = list(
        db.execute(
            select(CourierOffer).where(
                CourierOffer.status.in_([CourierOfferStatus.PENDING, CourierOfferStatus.ACCEPTED])
            )
        )
        .scalars()
        .all()
    )
    offer_by_courier = {o.courier_id: o for o in open_offers}

    courier_rows: list[AdminCourierOut] = []
    available_free = 0
    for c in couriers:
        active = offer_by_courier.get(c.id)
        if active is not None:
            state = "OFFER_PENDING" if active.status == CourierOfferStatus.PENDING else "ON_DELIVERY"
            active_order_id = active.order_id
        elif c.is_available:
            state = "AVAILABLE"
            active_order_id = None
            available_free += 1
        else:
            state = "OFFLINE"
            active_order_id = None
        courier_rows.append(
            AdminCourierOut(
                id=c.id,
                full_name=c.full_name,
                email=c.email,
                phone=c.phone,
                is_available=c.is_available,
                state=state,
                active_order_id=active_order_id,
                last_assigned_at=c.last_assigned_at,
            )
        )

    events = list(
        db.execute(select(OrderEvent).order_by(OrderEvent.id.desc()).limit(40))
        .scalars()
        .all()
    )

    kpis = {
        "total_orders": len(orders),
        "payment_pending": sum(1 for o in orders if o.status == OrderStatus.PAYMENT_PENDING),
        "finding_courier": sum(1 for o in orders if o.status == OrderStatus.FINDING_COURIER),
        "awaiting_acceptance": sum(1 for o in orders if o.status == OrderStatus.AWAITING_COURIER_ACCEPTANCE),
        "active_delivery": sum(
            1 for o in orders if o.status in {OrderStatus.COURIER_ACCEPTED, OrderStatus.OUT_FOR_DELIVERY}
        ),
        "delivered": sum(1 for o in orders if o.status == OrderStatus.DELIVERED),
        "cancelled_or_refunded": sum(
            1
            for o in orders
            if o.status in {OrderStatus.CANCELLED, OrderStatus.REFUND_PENDING, OrderStatus.REFUNDED}
        ),
        "available_couriers": available_free,
        "pending_payments": sum(
            1 for o in orders if o.payment is not None and o.payment.status == PaymentStatus.PENDING
        ),
    }

    return AdminOverviewOut(
        kpis=kpis,
        orders=[serialize_order(o, include_customer_otp=False, include_events=True) for o in orders],
        couriers=courier_rows,
        exceptions=[
            OrderEventOut(
                id=e.id,
                event_type=e.event_type,
                detail=e.detail,
                actor_user_id=e.actor_user_id,
                created_at=e.created_at,
            )
            for e in events
        ],
    )


@router.get("/orders/{order_id}", response_model=OrderDetailOut)
def admin_order_detail(
    order_id: int,
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Inspect a single order with full timeline, tracking, payment, and pickup status."""
    order = get_order_for_view(db, order_id)
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post("/orders/{order_id}/reconcile-payment", response_model=OrderDetailOut)
def admin_reconcile_payment(
    order_id: int,
    req: ReconcilePaymentRequest,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Reconcile a pending/uncertain payment and enqueue dispatch if captured."""
    order = reconcile_pending_payment(
        db,
        admin=admin,
        order_id=order_id,
        provider_payment_id=req.provider_payment_id,
        confirm_captured=req.confirm_captured,
    )
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post("/orders/{order_id}/requeue", response_model=OrderDetailOut)
def admin_requeue_order(
    order_id: int,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Requeue a stuck FINDING_COURIER or AWAITING_COURIER_ACCEPTANCE order."""
    order = requeue_order_dispatch(db, admin=admin, order_id=order_id)
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post("/orders/{order_id}/assign-courier", response_model=OrderDetailOut)
def admin_assign_courier(
    order_id: int,
    req: AssignCourierRequest,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Send an offer to or directly assign a specific courier for an order."""
    order = assign_order_to_courier(
        db,
        admin=admin,
        order_id=order_id,
        courier_id=req.courier_id,
        force=req.force,
        auto_accept=req.auto_accept,
    )
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post("/couriers/{courier_id}/availability", response_model=AdminCourierOut)
def admin_update_courier_availability(
    courier_id: int,
    req: CourierAvailabilityRequest,
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> AdminCourierOut:
    """Toggle a courier's online/offline availability from the admin console."""
    courier = db.scalar(
        select(User)
        .where(User.id == courier_id, User.role == UserRole.COURIER)
        .with_for_update()
    )
    if courier is None:
        raise HTTPException(status_code=404, detail="Courier not found")
    courier.is_available = req.is_available
    db.commit()
    db.refresh(courier)

    active = db.scalar(
        select(CourierOffer).where(
            CourierOffer.courier_id == courier.id,
            CourierOffer.status.in_([CourierOfferStatus.PENDING, CourierOfferStatus.ACCEPTED]),
        )
    )
    if active is not None:
        state = "OFFER_PENDING" if active.status == CourierOfferStatus.PENDING else "ON_DELIVERY"
        active_order_id = active.order_id
    elif courier.is_available:
        state = "AVAILABLE"
        active_order_id = None
    else:
        state = "OFFLINE"
        active_order_id = None
    return AdminCourierOut(
        id=courier.id,
        full_name=courier.full_name,
        email=courier.email,
        phone=courier.phone,
        is_available=courier.is_available,
        state=state,
        active_order_id=active_order_id,
        last_assigned_at=courier.last_assigned_at,
    )


@router.post("/orders/{order_id}/cancel", response_model=OrderDetailOut)
def admin_cancel_order(
    order_id: int,
    req: CancelOrderRequest,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Admin cancellation releasing stock/courier and requesting refund if paid."""
    order = cancel_order(db, actor=admin, order_id=order_id, reason=req.reason)
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post("/orders/{order_id}/refund", response_model=OrderDetailOut)
def admin_process_refund(
    order_id: int,
    req: ProcessRefundRequest,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> OrderDetailOut:
    """Approve/process or reject a full/partial refund for an order."""
    order = process_refund(
        db,
        admin=admin,
        order_id=order_id,
        refund_type=req.refund_type,
        amount_paise=req.amount_paise,
        reason=req.reason,
        approve=req.approve,
    )
    return serialize_order(order, include_customer_otp=False, include_events=True)


@router.post("/dispatch/run-once")
def admin_run_dispatch_once(
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    """Trigger one immediate dispatch cycle for operational diagnostics."""
    return run_dispatch_cycle(db)


@router.get("/pricing", response_model=PricingConfigOut)
def admin_get_pricing(
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> PricingConfigOut:
    """Return active delivery fee and platform fee configuration."""
    cfg = get_active_pricing_config(db)
    db.commit()
    return PricingConfigOut(
        id=cfg.id,
        name=cfg.name,
        base_delivery_fee=cfg.base_delivery_fee,
        extra_shop_fee=cfg.extra_shop_fee,
        platform_fee_percent=cfg.platform_fee_percent,
        min_platform_fee=cfg.min_platform_fee,
        tax_percent=cfg.tax_percent,
        free_delivery_threshold=cfg.free_delivery_threshold,
        updated_at=cfg.updated_at,
    )


@router.put("/pricing", response_model=PricingConfigOut)
def admin_update_pricing(
    req: PricingConfigUpdateRequest,
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> PricingConfigOut:
    """Update delivery charges and platform fees."""
    cfg = update_pricing_config(db, req)
    return PricingConfigOut(
        id=cfg.id,
        name=cfg.name,
        base_delivery_fee=cfg.base_delivery_fee,
        extra_shop_fee=cfg.extra_shop_fee,
        platform_fee_percent=cfg.platform_fee_percent,
        min_platform_fee=cfg.min_platform_fee,
        tax_percent=cfg.tax_percent,
        free_delivery_threshold=cfg.free_delivery_threshold,
        updated_at=cfg.updated_at,
    )


@router.get("/purchases", response_model=list[ShopPurchaseOut])
def admin_list_purchases(
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[ShopPurchaseOut]:
    """List all shop purchase records with estimated vs. actual spend variance."""
    rows = list(
        db.execute(
            select(ShopPurchase)
            .options(joinedload(ShopPurchase.shop))
            .order_by(ShopPurchase.id.desc())
        )
        .scalars()
        .all()
    )
    return [serialize_purchase(r) for r in rows]


@router.get("/refunds", response_model=list[RefundOut])
def admin_list_refunds(
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[RefundOut]:
    """List all refund requests and processed refunds."""
    rows = list(db.execute(select(Refund).order_by(Refund.id.desc())).scalars().all())
    return [serialize_refund(r) for r in rows]


@router.get("/settlements", response_model=list[SettlementOut])
def admin_list_settlements(
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[SettlementOut]:
    """List order settlement ledger entries."""
    rows = list(db.execute(select(Settlement).order_by(Settlement.id.desc())).scalars().all())
    return [serialize_settlement(r) for r in rows]


@router.post("/settlements/{order_id}/settle", response_model=SettlementOut)
def admin_mark_settled(
    order_id: int,
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> SettlementOut:
    """Mark an order settlement entry as SETTLED."""
    s = mark_settlement_settled(db, order_id=order_id)
    return serialize_settlement(s)


@router.get("/reports", response_model=ReportsSummaryOut)
def admin_reports(
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> ReportsSummaryOut:
    """Return revenue, order funnel, purchase variance, and courier performance metrics."""
    return build_reports_summary(db)


@router.get("/notifications/logs", response_model=list[NotificationDeliveryLogOut])
def admin_notification_logs(
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[NotificationDeliveryLogOut]:
    """List recent multi-channel (In-App, Push, SMS, WhatsApp) notification logs."""
    rows = list(
        db.execute(
            select(NotificationDeliveryLog)
            .order_by(NotificationDeliveryLog.id.desc())
            .limit(80)
        )
        .scalars()
        .all()
    )
    return [
        NotificationDeliveryLogOut(
            id=r.id,
            notification_id=r.notification_id,
            user_id=r.user_id,
            order_id=r.order_id,
            channel=r.channel,
            recipient=r.recipient,
            status=r.status,
            provider_ref=r.provider_ref,
            payload_preview=r.payload_preview,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/documents/{document_id}/verify", response_model=ScannedDocumentOut)
def admin_verify_document(
    document_id: int,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> ScannedDocumentOut:
    """Verify a scanned shop receipt, POD, or courier document."""
    doc = verify_scanned_document(db, admin=admin, document_id=document_id)
    return serialize_document(doc)


@router.get("/wallet")
def get_wallet(_: User = Depends(require_role(UserRole.ADMIN)), db: Session = Depends(get_db)):
    from app.services.wallet import summary
    return summary(db)


@router.post("/wallet/{entry_id}/settle")
def settle_wallet(entry_id: int, admin: User = Depends(require_role(UserRole.ADMIN)), db: Session = Depends(get_db)):
    from app.services.wallet import settle
    return settle(db, entry_id, admin)


@router.post("/purchases/{purchase_id}/approve", response_model=ShopPurchaseOut)
def approve_purchase(purchase_id: int, admin: User = Depends(require_role(UserRole.ADMIN)), db: Session = Depends(get_db)):
    from app.services.wallet import approve_purchase as approve
    return serialize_purchase(approve(db, purchase_id, admin))


@router.post("/wallet/adjustments")
def adjust_wallet(req: WalletAdjustmentRequest, admin: User = Depends(require_role(UserRole.ADMIN)), db: Session = Depends(get_db)):
    from app.services.wallet import credit, serialize_entry
    courier = db.scalar(select(User).where(User.id == req.courier_id, User.role == UserRole.COURIER).with_for_update())
    if courier is None:
        raise HTTPException(404, "Courier not found")
    entry = credit(db, courier_id=courier.id, order_id=None, kind="ADJUSTMENT", amount_paise=req.amount_paise,
                   source_key=f"adjustment:{admin.id}:{req.idempotency_key}", reason=req.reason, actor_id=admin.id)
    if (entry.courier_id, entry.amount_paise, entry.reason) != (courier.id, req.amount_paise, req.reason):
        raise HTTPException(409, "Adjustment key already used")
    db.commit()
    return serialize_entry(entry)


@router.post("/couriers/provision", response_model=UserSummary, status_code=201)
def admin_provision_courier(
    req: ProvisionCourierRequest,
    request: Request,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> UserSummary:
    """Provision an approved courier account requiring phone verification enrollment."""
    from app.security import hash_password, normalize_phone
    from app.services.auth_service import record_auth_audit
    from app.services.serializers import serialize_user

    email = req.email.strip().lower()
    phone_e164 = normalize_phone(req.phone)
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "An account with this email already exists.")
    if db.scalar(select(User.id).where(User.phone_normalized == phone_e164)):
        raise HTTPException(409, "An account with this phone number already exists.")
    courier = User(
        full_name=req.full_name.strip(),
        email=email,
        phone=phone_e164,
        phone_normalized=phone_e164,
        password_hash=hash_password(req.password),
        role=UserRole.COURIER,
        account_status=AccountStatus.PENDING_ENROLLMENT,
        is_available=False,
    )
    db.add(courier)
    db.flush()
    record_auth_audit(
        db,
        event_type="COURIER_PROVISIONED",
        detail=f"Provisioned courier {email} pending phone verification.",
        actor_user_id=admin.id,
        target_user_id=courier.id,
        request=request,
    )
    db.commit()
    return serialize_user(courier)


@router.post("/users/{user_id}/status", response_model=UserSummary)
def admin_update_user_status(
    user_id: int,
    req: UpdateAccountStatusRequest,
    request: Request,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> UserSummary:
    """Suspend or restore an account; suspension immediately revokes sessions without altering active orders."""
    from app.models import utcnow
    from app.services.auth_service import record_auth_audit, revoke_user_sessions
    from app.services.serializers import serialize_user

    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None:
        raise HTTPException(404, "User not found")
    old_status = target.account_status
    target.account_status = req.account_status
    if req.account_status == AccountStatus.SUSPENDED:
        target.suspended_at = utcnow()
        target.suspended_reason = req.reason.strip() or "Suspended by admin"
        target.is_available = False
        revoked = revoke_user_sessions(db, user_id=target.id, reason="SUSPENDED")
        event_type = "ACCOUNT_SUSPENDED"
        detail = f"Status {old_status} -> SUSPENDED; revoked {revoked} session(s). Reason: {target.suspended_reason}"
    else:
        target.suspended_at = None
        target.suspended_reason = None
        event_type = "ACCOUNT_STATUS_UPDATED"
        detail = f"Status {old_status} -> {req.account_status}. Reason: {req.reason.strip() or 'Admin update'}"
    record_auth_audit(
        db,
        event_type=event_type,
        detail=detail,
        actor_user_id=admin.id,
        target_user_id=target.id,
        request=request,
    )
    db.commit()
    return serialize_user(target)


@router.post("/users/{user_id}/role", response_model=UserSummary)
def admin_update_user_role(
    user_id: int,
    req: UpdateUserRoleRequest,
    request: Request,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> UserSummary:
    """Change a user's role with audit trail and immediate session revocation."""
    from app.services.auth_service import record_auth_audit, revoke_user_sessions
    from app.services.serializers import serialize_user

    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None:
        raise HTTPException(404, "User not found")
    old_role = target.role
    target.role = req.role
    revoked = revoke_user_sessions(db, user_id=target.id, reason="ROLE_CHANGED")
    record_auth_audit(
        db,
        event_type="ROLE_CHANGED",
        detail=f"Role {old_role} -> {req.role}; revoked {revoked} session(s). Reason: {req.reason.strip() or 'Admin update'}",
        actor_user_id=admin.id,
        target_user_id=target.id,
        request=request,
    )
    db.commit()
    return serialize_user(target)


@router.post("/users/{user_id}/revoke-sessions")
def admin_revoke_user_sessions(
    user_id: int,
    request: Request,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    """Immediately revoke all active sessions and push tokens for a user."""
    from app.services.auth_service import record_auth_audit, revoke_user_sessions

    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(404, "User not found")
    revoked = revoke_user_sessions(db, user_id=target.id, reason="ADMIN_REVOKED")
    record_auth_audit(
        db,
        event_type="ADMIN_SESSIONS_REVOKED",
        detail=f"Admin revoked {revoked} active session(s).",
        actor_user_id=admin.id,
        target_user_id=target.id,
        request=request,
    )
    db.commit()
    return {"revoked_sessions": revoked}


@router.post("/users/{user_id}/mfa/reset")
def admin_reset_user_mfa(
    user_id: int,
    request: Request,
    admin: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> dict:
    """Auditable Admin-initiated MFA reset forcing re-enrollment and revoking sessions."""
    from app.models import MfaRecoveryCode
    from sqlalchemy import delete as sa_delete
    from app.services.auth_service import record_auth_audit, revoke_user_sessions

    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None:
        raise HTTPException(404, "User not found")
    target.mfa_enabled = False
    target.mfa_secret_encrypted = None
    target.mfa_enrolled_at = None
    db.execute(sa_delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == target.id))
    revoked = revoke_user_sessions(db, user_id=target.id, reason="CREDENTIAL_RESET")
    record_auth_audit(
        db,
        event_type="ADMIN_MFA_RESET",
        detail=f"Admin reset MFA and revoked {revoked} session(s); re-enrollment required.",
        actor_user_id=admin.id,
        target_user_id=target.id,
        request=request,
    )
    db.commit()
    return {"mfa_reset": True, "revoked_sessions": revoked}


@router.get("/audit-logs", response_model=list[AuthAuditLogOut])
def admin_list_audit_logs(
    _: User = Depends(require_role(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[AuthAuditLogOut]:
    """List recent security audit events."""
    rows = list(db.scalars(select(AuthAuditLog).order_by(AuthAuditLog.id.desc()).limit(100)))
    return [
        AuthAuditLogOut(
            id=r.id,
            actor_user_id=r.actor_user_id,
            target_user_id=r.target_user_id,
            event_type=r.event_type,
            detail=r.detail,
            created_at=r.created_at,
        )
        for r in rows
    ]
