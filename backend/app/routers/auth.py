"""Unified role-specific authentication, single-session, SMS OTP, and Admin TOTP MFA endpoints."""

from __future__ import annotations

import hashlib
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import (
    AccountStatus,
    AuthSession,
    OtpPurpose,
    User,
    UserRole,
    utcnow,
)
from app.schemas import (
    AdminMfaEnrollOut,
    AdminMfaRecoverRequest,
    AdminMfaVerifyRequest,
    CourierEnrollRequest,
    CourierEnrollVerifyRequest,
    CustomerOtpVerifyRequest,
    FirebaseLoginRequest,
    LoginRequest,
    LoginResponse,
    OtpRequestIn,
    OtpRequestOut,
    PasswordResetRequestIn,
    PhoneChangeRequest,
    PhoneChangeVerifyRequest,
    RefreshTokenRequest,
    UserSummary,
)
from app.security import (
    ADMIN_REFRESH_COOKIE,
    create_access_token,
    get_current_session,
    get_current_user,
    get_current_user_allow_mfa_pending,
    hash_password,
    normalize_phone,
    password_needs_rehash,
    require_role,
    verify_password,
)
from app.services.auth_limits import limit_otp_request, limit_otp_verify, limit_sign_in
from app.services.auth_service import (
    clear_admin_auth_cookies,
    consume_recovery_code,
    create_single_active_session,
    generate_totp_enrollment,
    issue_otp_challenge,
    record_auth_audit,
    revoke_user_sessions,
    rotate_refresh_token,
    set_admin_auth_cookies,
    verify_otp_challenge,
    verify_user_totp,
)
from app.services.identity import verified_identity
from app.services.notifications import create_notification
from app.services.serializers import serialize_user

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
_dummy_hash = hash_password(uuid.uuid4().hex)


def _require_admin_mfa() -> bool:
    if os.getenv("ENVIRONMENT", "development").lower() == "production":
        return True
    return os.getenv("REQUIRE_ADMIN_MFA", "true").strip().lower() in {"1", "true", "yes", "on"}


def _login_notice(db: Session, user: User) -> None:
    if user.role == UserRole.CUSTOMER:
        create_notification(
            db,
            user_id=user.id,
            order_id=None,
            event_type="SIGNED_IN",
            dedup_key=f"login:{uuid.uuid4().hex}",
            title="Welcome to OneCart",
            body="You are signed in. Follow every shop pickup and your final bill in Orders.",
            channels=("IN_APP", "PUSH"),
        )


def _build_session_response(
    response: Response,
    *,
    user: User,
    issued: dict,
    mfa_required: bool = False,
    mfa_enrollment_required: bool = False,
) -> LoginResponse:
    if user.role == UserRole.ADMIN and issued["session"].client_type == "admin_web":
        set_admin_auth_cookies(
            response,
            access_token=issued["access_token"],
            refresh_token=issued["refresh_token"],
            csrf_token=issued["csrf_token"],
        )
    return LoginResponse(
        access_token=issued["access_token"],
        refresh_token=issued["refresh_token"] if issued["session"].client_type != "admin_web" else None,
        csrf_token=issued["csrf_token"],
        expires_in=issued["expires_in"],
        mfa_required=mfa_required,
        mfa_enrollment_required=mfa_enrollment_required,
        user=serialize_user(user),
    )


@router.post("/firebase", response_model=LoginResponse)
def firebase_login(
    req: FirebaseLoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> LoginResponse:
    limit_sign_in(db, request)
    claims = verified_identity(req.id_token)
    uid = claims["uid"]
    user = db.scalar(select(User).where(User.firebase_uid == uid))
    if user is None:
        email = claims.get("email", "").strip().lower() if claims.get("email_verified") is True else ""
        phone = normalize_phone(claims["phone_number"]) if claims.get("phone_number") else None
        if db.scalar(
            select(User.id).where(
                or_(
                    User.email == email if email else False,
                    User.phone_normalized == phone if phone else False,
                )
            )
        ):
            raise HTTPException(
                409,
                "An account already uses this email or mobile. Sign in with its existing method.",
            )
        user = User(
            firebase_uid=uid,
            email=email or f"phone-{hashlib.sha256(uid.encode()).hexdigest()}@identity.onecart.invalid",
            phone=phone,
            phone_normalized=phone,
            phone_verified_at=utcnow() if phone else None,
            full_name=(claims.get("name") or "OneCart customer")[:120],
            password_hash="external-auth-only",
            role=UserRole.CUSTOMER,
            account_status=AccountStatus.ACTIVE,
            is_available=True,
        )
        db.add(user)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            user = db.scalar(select(User).where(User.firebase_uid == uid))
            if user is None:
                raise HTTPException(409, "This identity is already associated with an account")
    if user.role != UserRole.CUSTOMER:
        raise HTTPException(403, "Use a customer account")
    if user.account_status == AccountStatus.SUSPENDED:
        raise HTTPException(403, "Account is suspended. Contact support.")
    _login_notice(db, user)
    db.commit()
    return LoginResponse(access_token=f"firebase:{req.id_token}", user=serialize_user(user))


@router.post("/login", response_model=LoginResponse)
def login(
    req: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> LoginResponse:
    """Authenticate account with email & Argon2id password, enforcing single active session & Admin MFA."""
    if os.getenv("ENABLE_PASSWORD_LOGIN", "true").lower() != "true":
        raise HTTPException(403, "Password sign-in is disabled. Use mobile OTP sign-in.")
    normalized_email = req.email.strip().lower()
    limit_sign_in(db, request, normalized_email)
    user = db.scalar(select(User).where(User.email == normalized_email))
    valid_password = verify_password(req.password, user.password_hash if user else _dummy_hash)
    if user is None or not valid_password:
        record_auth_audit(
            db,
            event_type="LOGIN_FAILED",
            detail="Invalid email or password attempt.",
            target_user_id=user.id if user else None,
            request=request,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if user.account_status == AccountStatus.SUSPENDED:
        record_auth_audit(
            db,
            event_type="LOGIN_BLOCKED_SUSPENDED",
            detail="Suspended account attempted sign-in.",
            target_user_id=user.id,
            request=request,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is suspended. Contact support.",
        )

    # Seamlessly upgrade legacy PBKDF2-SHA256 hashes to Argon2id on successful sign-in.
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(req.password)

    require_mfa = user.role == UserRole.ADMIN and _require_admin_mfa()
    mfa_enrollment_required = bool(require_mfa and not user.mfa_enabled)
    mfa_required = bool(require_mfa and user.mfa_enabled)
    effective_client_type = "admin_web" if (user.role == UserRole.ADMIN and req.client_type == "admin_web") else req.client_type

    issued = create_single_active_session(
        db,
        user=user,
        client_type=effective_client_type,
        device_id=req.device_id,
        mfa_verified=(not require_mfa),
        mfa_enrollment_required=mfa_enrollment_required,
        request=request,
    )
    record_auth_audit(
        db,
        event_type="LOGIN_SUCCESS",
        detail=f"Password sign-in succeeded ({effective_client_type}, mfa_required={mfa_required}, mfa_enroll={mfa_enrollment_required}).",
        actor_user_id=user.id,
        target_user_id=user.id,
        request=request,
    )
    _login_notice(db, user)
    db.commit()
    return _build_session_response(
        response,
        user=user,
        issued=issued,
        mfa_required=mfa_required,
        mfa_enrollment_required=mfa_enrollment_required,
    )


@router.post("/otp/request", response_model=OtpRequestOut)
def request_customer_otp(
    req: OtpRequestIn,
    request: Request,
    db: Session = Depends(get_db),
) -> OtpRequestOut:
    """Send a short-lived, single-use, purpose-scoped SMS OTP with generic anti-enumeration response."""
    phone_e164 = normalize_phone(req.phone)
    limit_otp_request(db, request, req.purpose, phone_e164)
    settings = get_settings()

    user = db.scalar(select(User).where(User.phone_normalized == phone_e164))
    delivery_status = "suppressed"
    if req.purpose in {OtpPurpose.CUSTOMER_LOGIN, OtpPurpose.CUSTOMER_SIGNUP}:
        # Only create customer OTPs if phone is unbound or belongs to a non-suspended customer.
        if user is None or (user.role == UserRole.CUSTOMER and user.account_status != AccountStatus.SUSPENDED):
            _, delivery_status = issue_otp_challenge(
                db,
                destination_normalized=phone_e164,
                purpose=req.purpose,
                user_id=user.id if user else None,
                request=request,
                resend=req.resend,
            )
    elif req.purpose in {OtpPurpose.COURIER_LOGIN, OtpPurpose.COURIER_ENROLLMENT}:
        # Only provisioned, non-suspended courier accounts receive courier SMS codes.
        if user is not None and user.role == UserRole.COURIER and user.account_status != AccountStatus.SUSPENDED:
            _, delivery_status = issue_otp_challenge(
                db,
                destination_normalized=phone_e164,
                purpose=req.purpose,
                user_id=user.id,
                request=request,
                resend=req.resend,
            )
    db.commit()
    return OtpRequestOut(
        message="If this mobile number is eligible, a 6-digit verification code has been sent.",
        expires_in=settings.auth_otp_ttl_seconds,
        resend_after=settings.auth_otp_resend_cooldown_seconds,
        delivery_status=delivery_status if settings.allow_simulated_sms else "queued",
    )


@router.post("/customer/otp/verify", response_model=LoginResponse)
def verify_customer_otp(
    req: CustomerOtpVerifyRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> LoginResponse:
    """Sign up or sign in a CUSTOMER using a verified mobile OTP (never grants Courier/Admin)."""
    phone_e164 = normalize_phone(req.phone)
    limit_otp_verify(db, request, OtpPurpose.CUSTOMER_LOGIN, phone_e164)

    # Check both CUSTOMER_LOGIN and CUSTOMER_SIGNUP challenges strictly separated from delivery OTP.
    challenge = None
    for purpose in (OtpPurpose.CUSTOMER_LOGIN, OtpPurpose.CUSTOMER_SIGNUP):
        try:
            challenge = verify_otp_challenge(
                db,
                destination_normalized=phone_e164,
                purpose=purpose,
                candidate_code=req.code,
            )
            break
        except HTTPException as exc:
            if exc.status_code == 429:
                raise
            continue
    if challenge is None:
        raise HTTPException(400, "Invalid or expired verification code.")

    user = db.scalar(select(User).where(User.phone_normalized == phone_e164))
    if user is None:
        safe_email = f"mobile-{hashlib.sha256(phone_e164.encode()).hexdigest()[:24]}@mobile.onecart.local"
        user = User(
            full_name=(req.full_name or "OneCart Customer").strip()[:120] or "OneCart Customer",
            email=safe_email,
            phone=phone_e164,
            phone_normalized=phone_e164,
            phone_verified_at=utcnow(),
            password_hash="external-auth-only",
            role=UserRole.CUSTOMER,  # Always server-assigned!
            account_status=AccountStatus.ACTIVE,
            is_available=True,
        )
        db.add(user)
        db.flush()
    else:
        if user.role != UserRole.CUSTOMER:
            raise HTTPException(403, "Use your assigned role sign-in flow.")
        if user.account_status == AccountStatus.SUSPENDED:
            raise HTTPException(403, "Account is suspended. Contact support.")
        user.phone_verified_at = user.phone_verified_at or utcnow()

    issued = create_single_active_session(
        db,
        user=user,
        client_type="mobile",
        device_id=req.device_id,
        mfa_verified=False,
        mfa_enrollment_required=False,
        request=request,
    )
    record_auth_audit(
        db,
        event_type="CUSTOMER_OTP_LOGIN",
        detail="Customer signed in via verified mobile OTP.",
        actor_user_id=user.id,
        target_user_id=user.id,
        request=request,
    )
    _login_notice(db, user)
    db.commit()
    return _build_session_response(response, user=user, issued=issued)


@router.post("/customer/phone/request", response_model=OtpRequestOut)
def request_phone_change(
    req: PhoneChangeRequest,
    request: Request,
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> OtpRequestOut:
    """Verify ownership of a NEW mobile number before updating a customer account."""
    new_e164 = normalize_phone(req.new_phone)
    limit_otp_request(db, request, OtpPurpose.CUSTOMER_PHONE_CHANGE, new_e164)
    conflict = db.scalar(
        select(User.id).where(User.phone_normalized == new_e164, User.id != customer.id)
    )
    if conflict is not None:
        raise HTTPException(409, "That mobile number is already linked to another account.")
    settings = get_settings()
    _, status_str = issue_otp_challenge(
        db,
        destination_normalized=new_e164,
        purpose=OtpPurpose.CUSTOMER_PHONE_CHANGE,
        user_id=customer.id,
        request=request,
        resend=req.resend,
    )
    db.commit()
    return OtpRequestOut(
        message="Verification code sent to your new mobile number.",
        expires_in=settings.auth_otp_ttl_seconds,
        resend_after=settings.auth_otp_resend_cooldown_seconds,
        delivery_status=status_str if settings.allow_simulated_sms else "queued",
    )


@router.post("/customer/phone/verify", response_model=UserSummary)
def verify_phone_change(
    req: PhoneChangeVerifyRequest,
    request: Request,
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> UserSummary:
    """Complete verified phone number update for the authenticated customer."""
    new_e164 = normalize_phone(req.new_phone)
    limit_otp_verify(db, request, OtpPurpose.CUSTOMER_PHONE_CHANGE, new_e164)
    challenge = verify_otp_challenge(
        db,
        destination_normalized=new_e164,
        purpose=OtpPurpose.CUSTOMER_PHONE_CHANGE,
        candidate_code=req.code,
    )
    if challenge.user_id != customer.id:
        raise HTTPException(403, "Verification code does not belong to this account.")
    conflict = db.scalar(
        select(User.id).where(User.phone_normalized == new_e164, User.id != customer.id)
    )
    if conflict is not None:
        raise HTTPException(409, "That mobile number is already linked to another account.")
    customer.phone = new_e164
    customer.phone_normalized = new_e164
    customer.phone_verified_at = utcnow()
    record_auth_audit(
        db,
        event_type="PHONE_UPDATED",
        detail="Customer verified and updated mobile number.",
        actor_user_id=customer.id,
        target_user_id=customer.id,
        request=request,
    )
    db.commit()
    return serialize_user(customer)


@router.post("/courier/enroll/request", response_model=OtpRequestOut)
def courier_enroll_request(
    req: CourierEnrollRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> OtpRequestOut:
    """Send phone verification OTP only to an individually provisioned courier account."""
    email = req.email.strip().lower()
    phone_e164 = normalize_phone(req.phone)
    limit_otp_request(db, request, OtpPurpose.COURIER_ENROLLMENT, f"{email}:{phone_e164}")
    settings = get_settings()
    user = db.scalar(
        select(User).where(
            User.email == email,
            User.role == UserRole.COURIER,
            User.account_status != AccountStatus.SUSPENDED,
        )
    )
    status_str = "suppressed"
    if user is not None:
        # Must match provisioned phone or have no conflicting owner.
        provisioned_match = user.phone_normalized in {None, phone_e164}
        conflict = db.scalar(
            select(User.id).where(User.phone_normalized == phone_e164, User.id != user.id)
        )
        if provisioned_match and conflict is None:
            _, status_str = issue_otp_challenge(
                db,
                destination_normalized=phone_e164,
                purpose=OtpPurpose.COURIER_ENROLLMENT,
                user_id=user.id,
                request=request,
                resend=req.resend,
            )
    db.commit()
    return OtpRequestOut(
        message="If this courier account is eligible, a verification code has been sent.",
        expires_in=settings.auth_otp_ttl_seconds,
        resend_after=settings.auth_otp_resend_cooldown_seconds,
        delivery_status=status_str if settings.allow_simulated_sms else "queued",
    )


@router.post("/courier/enroll/verify", response_model=LoginResponse)
def courier_enroll_verify(
    req: CourierEnrollVerifyRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> LoginResponse:
    """Verify phone ownership for a provisioned courier, activate account, and issue one active session."""
    email = req.email.strip().lower()
    phone_e164 = normalize_phone(req.phone)
    limit_otp_verify(db, request, OtpPurpose.COURIER_ENROLLMENT, f"{email}:{phone_e164}")
    challenge = verify_otp_challenge(
        db,
        destination_normalized=phone_e164,
        purpose=OtpPurpose.COURIER_ENROLLMENT,
        candidate_code=req.code,
    )
    user = db.scalar(select(User).where(User.email == email, User.role == UserRole.COURIER))
    if user is None or challenge.user_id != user.id:
        raise HTTPException(400, "Invalid or expired verification code.")
    if user.account_status == AccountStatus.SUSPENDED:
        raise HTTPException(403, "Account is suspended. Contact operations.")
    user.phone = phone_e164
    user.phone_normalized = phone_e164
    user.phone_verified_at = utcnow()
    user.account_status = AccountStatus.ACTIVE
    issued = create_single_active_session(
        db,
        user=user,
        client_type="mobile",
        device_id=req.device_id,
        request=request,
    )
    record_auth_audit(
        db,
        event_type="COURIER_ENROLLED",
        detail="Provisioned courier verified phone and activated session.",
        actor_user_id=user.id,
        target_user_id=user.id,
        request=request,
    )
    db.commit()
    return _build_session_response(response, user=user, issued=issued)


@router.post("/admin/mfa/enroll", response_model=AdminMfaEnrollOut)
def admin_mfa_enroll(
    request: Request,
    user: User = Depends(get_current_user_allow_mfa_pending),
    db: Session = Depends(get_db),
) -> AdminMfaEnrollOut:
    """Start mandatory TOTP MFA enrollment for an authenticated Admin account."""
    if user.role != UserRole.ADMIN:
        raise HTTPException(403, "Admin access required")
    secret, uri, recovery_codes = generate_totp_enrollment(db, user)
    record_auth_audit(
        db,
        event_type="ADMIN_MFA_ENROLL_STARTED",
        detail="Admin initiated TOTP MFA enrollment.",
        actor_user_id=user.id,
        target_user_id=user.id,
        request=request,
    )
    db.commit()
    return AdminMfaEnrollOut(secret=secret, otpauth_uri=uri, recovery_codes=recovery_codes)


@router.post("/admin/mfa/confirm", response_model=LoginResponse)
def admin_mfa_confirm(
    req: AdminMfaVerifyRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user_allow_mfa_pending),
    db: Session = Depends(get_db),
) -> LoginResponse:
    """Confirm TOTP enrollment with a valid 6-digit authenticator code and activate full Admin access."""
    if user.role != UserRole.ADMIN:
        raise HTTPException(403, "Admin access required")
    limit_otp_verify(db, request, "ADMIN_MFA_CONFIRM", str(user.id))
    if not verify_user_totp(user, req.code):
        raise HTTPException(400, "Invalid authenticator code.")
    user.mfa_enabled = True
    user.mfa_enrolled_at = utcnow()
    sess = get_current_session(request)
    if sess is not None:
        sess.mfa_verified = True
        sess.mfa_enrollment_required = False
        access_token = create_access_token(
            user, session_id=sess.id, mfa_verified=True, mfa_enrollment_required=False
        )
        issued = {
            "session": sess,
            "access_token": access_token,
            "refresh_token": "",
            "csrf_token": request.cookies.get("onecart_admin_csrf"),
            "expires_in": get_settings().jwt_expire_minutes * 60,
        }
        record_auth_audit(
            db,
            event_type="ADMIN_MFA_ENROLLED",
            detail="Admin completed TOTP MFA enrollment.",
            actor_user_id=user.id,
            target_user_id=user.id,
            request=request,
        )
        db.commit()
        if sess.client_type == "admin_web":
            samesite = get_settings().auth_cookie_samesite
            response.set_cookie(
                key="onecart_admin_access",
                value=access_token,
                httponly=True,
                secure=get_settings().auth_cookie_secure,
                samesite=samesite if samesite in {"lax", "strict", "none"} else "lax",
                max_age=get_settings().jwt_expire_minutes * 60,
                path="/",
            )
        return LoginResponse(
            access_token=access_token,
            csrf_token=issued["csrf_token"],
            expires_in=issued["expires_in"],
            mfa_required=False,
            mfa_enrollment_required=False,
            user=serialize_user(user),
        )
    raise HTTPException(401, "Session missing.")


@router.post("/admin/mfa/verify", response_model=LoginResponse)
def admin_mfa_verify(
    req: AdminMfaVerifyRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user_allow_mfa_pending),
    db: Session = Depends(get_db),
) -> LoginResponse:
    """Verify TOTP code or single-use recovery code for an active Admin session."""
    if user.role != UserRole.ADMIN:
        raise HTTPException(403, "Admin access required")
    limit_otp_verify(db, request, "ADMIN_MFA_VERIFY", str(user.id))
    ok = verify_user_totp(user, req.code)
    used_recovery = False
    if not ok:
        used_recovery = consume_recovery_code(db, user, req.code)
        ok = used_recovery
    if not ok:
        record_auth_audit(
            db,
            event_type="ADMIN_MFA_FAILED",
            detail="Invalid TOTP or recovery code submitted.",
            actor_user_id=user.id,
            target_user_id=user.id,
            request=request,
        )
        db.commit()
        raise HTTPException(400, "Invalid authenticator or recovery code.")

    sess = get_current_session(request)
    if sess is None:
        raise HTTPException(401, "Session missing.")
    sess.mfa_verified = True
    sess.mfa_enrollment_required = False
    access_token = create_access_token(
        user, session_id=sess.id, mfa_verified=True, mfa_enrollment_required=False
    )
    record_auth_audit(
        db,
        event_type="ADMIN_MFA_VERIFIED_RECOVERY" if used_recovery else "ADMIN_MFA_VERIFIED",
        detail="Admin verified MFA using single-use recovery code." if used_recovery else "Admin verified TOTP MFA.",
        actor_user_id=user.id,
        target_user_id=user.id,
        request=request,
    )
    db.commit()
    if sess.client_type == "admin_web":
        samesite = get_settings().auth_cookie_samesite
        response.set_cookie(
            key="onecart_admin_access",
            value=access_token,
            httponly=True,
            secure=get_settings().auth_cookie_secure,
            samesite=samesite if samesite in {"lax", "strict", "none"} else "lax",
            max_age=get_settings().jwt_expire_minutes * 60,
            path="/",
        )
    return LoginResponse(
        access_token=access_token,
        csrf_token=request.cookies.get("onecart_admin_csrf"),
        expires_in=get_settings().jwt_expire_minutes * 60,
        mfa_required=False,
        mfa_enrollment_required=False,
        user=serialize_user(user),
    )


@router.post("/admin/mfa/recover", response_model=LoginResponse)
def admin_mfa_recover(
    req: AdminMfaRecoverRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> LoginResponse:
    """Auditable Admin MFA recovery using password + single-use recovery code (forces re-enrollment)."""
    email = req.email.strip().lower()
    limit_sign_in(db, request, email)
    user = db.scalar(select(User).where(User.email == email, User.role == UserRole.ADMIN))
    valid_pw = verify_password(req.password, user.password_hash if user else _dummy_hash)
    if user is None or not valid_pw or not consume_recovery_code(db, user, req.recovery_code):
        raise HTTPException(401, "Invalid credentials or recovery code.")
    user.mfa_enabled = False
    user.mfa_secret_encrypted = None
    user.mfa_enrolled_at = None
    issued = create_single_active_session(
        db,
        user=user,
        client_type="admin_web",
        mfa_verified=False,
        mfa_enrollment_required=True,
        request=request,
    )
    record_auth_audit(
        db,
        event_type="ADMIN_MFA_RECOVERY_RESET",
        detail="Admin used recovery code to reset MFA; mandatory re-enrollment started.",
        actor_user_id=user.id,
        target_user_id=user.id,
        request=request,
    )
    db.commit()
    return _build_session_response(
        response,
        user=user,
        issued=issued,
        mfa_required=False,
        mfa_enrollment_required=True,
    )


@router.post("/password/reset/request")
def password_reset_request(
    req: PasswordResetRequestIn,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    """Generic account-enumeration-safe password recovery request."""
    limit_sign_in(db, request, req.email.strip().lower())
    record_auth_audit(
        db,
        event_type="PASSWORD_RESET_REQUESTED",
        detail="Password reset request received (generic response returned).",
        request=request,
    )
    db.commit()
    return {"message": "If an account exists for that email, recovery instructions have been queued."}


@router.post("/refresh", response_model=LoginResponse)
def refresh_session(
    request: Request,
    response: Response,
    req: RefreshTokenRequest | None = None,
    db: Session = Depends(get_db),
) -> LoginResponse:
    """Rotate refresh token and issue a fresh short-lived access token for the active session."""
    raw_refresh = (req.refresh_token if req else None) or request.cookies.get(ADMIN_REFRESH_COOKIE)
    if not raw_refresh:
        raise HTTPException(401, "Refresh token required")
    rotated = rotate_refresh_token(db, refresh_token=raw_refresh, request=request)
    db.commit()
    user = rotated["user"]
    sess: AuthSession = rotated["session"]
    return _build_session_response(
        response,
        user=user,
        issued=rotated,
        mfa_required=(user.role == UserRole.ADMIN and not sess.mfa_verified and not sess.mfa_enrollment_required),
        mfa_enrollment_required=sess.mfa_enrollment_required,
    )


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user_allow_mfa_pending),
    db: Session = Depends(get_db),
) -> dict:
    """Revoke the current active session, invalidate linked push token, and clear Admin cookies."""
    sess = get_current_session(request)
    if sess is not None:
        revoke_user_sessions(db, user_id=user.id, reason="SIGNED_OUT")
        record_auth_audit(
            db,
            event_type="LOGOUT",
            detail=f"User signed out from {sess.client_type}.",
            actor_user_id=user.id,
            target_user_id=user.id,
            request=request,
        )
        db.commit()
    clear_admin_auth_cookies(response)
    return {"signed_out": True}


@router.get("/me", response_model=UserSummary)
def me(user: User = Depends(get_current_user_allow_mfa_pending)) -> UserSummary:
    """Return the currently authenticated user's profile."""
    return serialize_user(user)
