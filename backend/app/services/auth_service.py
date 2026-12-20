"""Shared authentication, single-session management, SMS OTP, Admin TOTP MFA, and security audit service."""

from __future__ import annotations

from datetime import timedelta
import logging
import secrets
from typing import Any
import uuid

from fastapi import HTTPException, Request, Response, status
import httpx
import pyotp
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    AccountStatus,
    AuthAuditLog,
    AuthSession,
    MfaRecoveryCode,
    OtpChallenge,
    OtpPurpose,
    PushDevice,
    SessionStatus,
    User,
    UserRole,
    utcnow,
)
from app.security import (
    ADMIN_ACCESS_COOKIE,
    ADMIN_CSRF_COOKIE,
    ADMIN_REFRESH_COOKIE,
    create_access_token,
    decrypt_mfa_secret,
    encrypt_mfa_secret,
    generate_otp_code,
    hash_auth_otp_code,
    hash_ip,
    hash_opaque_token,
    normalize_phone,
    verify_auth_otp_digest,
)

logger = logging.getLogger("onecart.auth")


def record_auth_audit(
    db: Session,
    *,
    event_type: str,
    detail: str,
    actor_user_id: int | None = None,
    target_user_id: int | None = None,
    request: Request | None = None,
) -> None:
    """Append an immutable security audit event (never log OTPs, passwords, or tokens)."""
    ip = request.client.host if (request and request.client) else None
    db.add(
        AuthAuditLog(
            actor_user_id=actor_user_id,
            target_user_id=target_user_id,
            event_type=event_type,
            detail=detail[:500],
            ip_hash=hash_ip(ip) if ip else None,
        )
    )


def revoke_user_sessions(
    db: Session,
    *,
    user_id: int,
    reason: str,
    replaced_by_session_id: str | None = None,
    keep_session_id: str | None = None,
) -> int:
    """Revoke active sessions for a user and invalidate their linked push registrations."""
    now = utcnow()
    stmt = select(AuthSession).where(
        AuthSession.user_id == user_id,
        AuthSession.status == SessionStatus.ACTIVE,
    )
    if keep_session_id:
        stmt = stmt.where(AuthSession.id != keep_session_id)
    active_sessions = list(db.scalars(stmt.with_for_update()))
    revoked_ids: list[str] = []
    for sess in active_sessions:
        sess.status = SessionStatus.REVOKED
        sess.revoked_at = now
        sess.revoked_reason = reason
        if replaced_by_session_id:
            sess.replaced_by_session_id = replaced_by_session_id
        revoked_ids.append(sess.id)

    if revoked_ids:
        db.execute(delete(PushDevice).where(PushDevice.session_id.in_(revoked_ids)))
    # On full revocation (suspension/reset), also drop any legacy unlinked push tokens.
    if keep_session_id is None and reason in {"SUSPENDED", "CREDENTIAL_RESET", "ADMIN_REVOKED"}:
        db.execute(delete(PushDevice).where(PushDevice.user_id == user_id))
    return len(revoked_ids)


def create_single_active_session(
    db: Session,
    *,
    user: User,
    client_type: str = "mobile",
    device_id: str | None = None,
    mfa_verified: bool = False,
    mfa_enrollment_required: bool = False,
    request: Request | None = None,
) -> dict[str, Any]:
    """Atomically revoke any existing active session and create one new active session.

    Uses row-level locking on `users` combined with partial unique index
    `uq_auth_sessions_one_active_per_user` so concurrent logins leave exactly one active session.
    """
    locked_user = db.scalar(select(User).where(User.id == user.id).with_for_update())
    if locked_user is None:
        raise HTTPException(status_code=401, detail="User not found")
    if locked_user.account_status == AccountStatus.SUSPENDED:
        raise HTTPException(status_code=403, detail="Account is suspended. Contact support.")

    settings = get_settings()
    now = utcnow()
    session_id = uuid.uuid4().hex
    refresh_token = secrets.token_urlsafe(36)
    csrf_token = secrets.token_urlsafe(24) if client_type == "admin_web" else None

    revoked_count = revoke_user_sessions(
        db,
        user_id=locked_user.id,
        reason="SUPERSEDED",
        replaced_by_session_id=session_id,
    )
    if revoked_count:
        # Invalidate old device unlinked push tokens too when a new device takes over.
        db.execute(
            delete(PushDevice).where(
                PushDevice.user_id == locked_user.id,
                PushDevice.session_id.is_(None),
            )
        )
        record_auth_audit(
            db,
            event_type="SESSION_SUPERSEDED",
            detail=f"Previous session revoked by new {client_type} sign-in.",
            actor_user_id=locked_user.id,
            target_user_id=locked_user.id,
            request=request,
        )

    ip = request.client.host if (request and request.client) else None
    user_agent = (request.headers.get("user-agent", "")[:250] or None) if request else None
    auth_session = AuthSession(
        id=session_id,
        user_id=locked_user.id,
        client_type=client_type,
        status=SessionStatus.ACTIVE,
        device_id=(device_id or None),
        refresh_token_hash=hash_opaque_token(refresh_token),
        csrf_token_hash=hash_opaque_token(csrf_token) if csrf_token else None,
        mfa_verified=mfa_verified,
        mfa_enrollment_required=mfa_enrollment_required,
        expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        ip_hash=hash_ip(ip) if ip else None,
        user_agent=user_agent,
        created_at=now,
        last_seen_at=now,
    )
    db.add(auth_session)
    db.flush()

    access_token = create_access_token(
        locked_user,
        session_id=session_id,
        mfa_verified=mfa_verified,
        mfa_enrollment_required=mfa_enrollment_required,
    )
    return {
        "session": auth_session,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "csrf_token": csrf_token,
        "expires_in": settings.jwt_expire_minutes * 60,
    }


def rotate_refresh_token(
    db: Session,
    *,
    refresh_token: str,
    request: Request | None = None,
) -> dict[str, Any]:
    """Rotate refresh token for an active session; revoke immediately if invalid or reused."""
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token required")
    token_hash = hash_opaque_token(refresh_token)
    auth_session = db.scalar(
        select(AuthSession).where(AuthSession.refresh_token_hash == token_hash).with_for_update()
    )
    now = utcnow()
    if auth_session is None:
        raise HTTPException(
            status_code=401,
            detail="Your session has expired or been replaced by another device.",
            headers={"X-Auth-Reason": "SESSION_INVALID"},
        )
    if auth_session.status != SessionStatus.ACTIVE or auth_session.revoked_at is not None or auth_session.expires_at <= now:
        reason = "SESSION_SUPERSEDED" if auth_session.revoked_reason == "SUPERSEDED" else "SESSION_REVOKED"
        raise HTTPException(
            status_code=401,
            detail="Your session was ended because your account signed in on another device."
            if reason == "SESSION_SUPERSEDED"
            else "Your session has expired. Please sign in again.",
            headers={"X-Auth-Reason": reason},
        )
    user = db.get(User, auth_session.user_id)
    if user is None or user.account_status == AccountStatus.SUSPENDED:
        revoke_user_sessions(db, user_id=auth_session.user_id, reason="SUSPENDED")
        db.commit()
        raise HTTPException(
            status_code=401,
            detail="Account suspended. Contact support.",
            headers={"X-Auth-Reason": "ACCOUNT_SUSPENDED"},
        )

    settings = get_settings()
    new_refresh = secrets.token_urlsafe(36)
    new_csrf = secrets.token_urlsafe(24) if auth_session.client_type == "admin_web" else None
    auth_session.refresh_token_hash = hash_opaque_token(new_refresh)
    if new_csrf:
        auth_session.csrf_token_hash = hash_opaque_token(new_csrf)
    auth_session.last_seen_at = now
    auth_session.expires_at = now + timedelta(days=settings.refresh_token_expire_days)
    db.flush()

    access_token = create_access_token(
        user,
        session_id=auth_session.id,
        mfa_verified=auth_session.mfa_verified,
        mfa_enrollment_required=auth_session.mfa_enrollment_required,
    )
    return {
        "user": user,
        "session": auth_session,
        "access_token": access_token,
        "refresh_token": new_refresh,
        "csrf_token": new_csrf,
        "expires_in": settings.jwt_expire_minutes * 60,
    }


def set_admin_auth_cookies(
    response: Response,
    *,
    access_token: str,
    refresh_token: str,
    csrf_token: str | None,
) -> None:
    """Attach Secure/HttpOnly session cookies and double-submit CSRF cookie for Admin Web."""
    settings = get_settings()
    samesite = settings.auth_cookie_samesite if settings.auth_cookie_samesite in {"lax", "strict", "none"} else "lax"
    response.set_cookie(
        key=ADMIN_ACCESS_COOKIE,
        value=access_token,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite=samesite,
        max_age=settings.jwt_expire_minutes * 60,
        path="/",
    )
    response.set_cookie(
        key=ADMIN_REFRESH_COOKIE,
        value=refresh_token,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite=samesite,
        max_age=settings.refresh_token_expire_days * 86400,
        path="/api/v1/auth",
    )
    if csrf_token:
        response.set_cookie(
            key=ADMIN_CSRF_COOKIE,
            value=csrf_token,
            httponly=False,
            secure=settings.auth_cookie_secure,
            samesite=samesite,
            max_age=settings.refresh_token_expire_days * 86400,
            path="/",
        )


def clear_admin_auth_cookies(response: Response) -> None:
    """Clear Admin Web session and CSRF cookies."""
    response.delete_cookie(ADMIN_ACCESS_COOKIE, path="/")
    response.delete_cookie(ADMIN_REFRESH_COOKIE, path="/api/v1/auth")
    response.delete_cookie(ADMIN_CSRF_COOKIE, path="/")


# --- SMS Dispatch (Provider in env; simulated strictly restricted to isolated tests) ---
_TEST_SMS_SINK: list[dict[str, str]] | None = None


def enable_test_sms_sink(sink: list[dict[str, str]] | None) -> None:
    """Attach an in-memory SMS sink strictly for isolated automated tests."""
    global _TEST_SMS_SINK
    _TEST_SMS_SINK = sink


def send_sms_otp(destination_e164: str, purpose: str, code: str) -> str:
    """Dispatch an SMS OTP via configured provider. Never logs or returns the OTP code."""
    settings = get_settings()
    if _TEST_SMS_SINK is not None and settings.allow_simulated_sms:
        _TEST_SMS_SINK.append({"to": destination_e164, "purpose": purpose, "code": code})
        return "simulated"
    if settings.sms_provider == "http" and settings.sms_provider_url and settings.sms_provider_token:
        try:
            resp = httpx.post(
                settings.sms_provider_url,
                json={"to": destination_e164, "message": f"Your OneCart verification code is {code}. Valid for {settings.auth_otp_ttl_seconds // 60} minutes."},
                headers={"Authorization": f"Bearer {settings.sms_provider_token}"},
                timeout=8,
            )
            resp.raise_for_status()
            return "sent"
        except httpx.HTTPError as exc:
            logger.error("SMS provider failed for purpose=%s", purpose)
            raise HTTPException(503, "SMS service is temporarily unavailable. Please try again.") from exc
    logger.warning("SMS provider unconfigured; OTP delivery skipped for purpose=%s", purpose)
    return "unconfigured"


def issue_otp_challenge(
    db: Session,
    *,
    destination_normalized: str,
    purpose: str,
    user_id: int | None = None,
    request: Request | None = None,
    resend: bool = False,
) -> tuple[OtpChallenge, str]:
    """Create or resend a single-use, purpose-scoped OTP challenge.

    Resending NEVER resets `attempts_used`.
    """
    settings = get_settings()
    now = utcnow()
    existing = db.scalar(
        select(OtpChallenge)
        .where(
            OtpChallenge.destination_normalized == destination_normalized,
            OtpChallenge.purpose == purpose,
            OtpChallenge.consumed_at.is_(None),
            OtpChallenge.expires_at > now,
        )
        .order_by(OtpChallenge.created_at.desc())
        .with_for_update()
    )
    if existing is not None:
        elapsed = (now - existing.last_sent_at).total_seconds()
        if elapsed < settings.auth_otp_resend_cooldown_seconds:
            wait = max(1, int(settings.auth_otp_resend_cooldown_seconds - elapsed))
            raise HTTPException(
                429,
                f"Please wait {wait}s before requesting another code.",
                headers={"Retry-After": str(wait)},
            )
        if existing.attempts_used >= existing.max_attempts:
            raise HTTPException(
                429,
                "Too many invalid attempts. Wait until this verification window expires.",
                headers={"Retry-After": str(settings.auth_otp_ttl_seconds)},
            )
        code = generate_otp_code()
        existing.code_digest = hash_auth_otp_code(existing.id, purpose, code)
        existing.resend_count += 1
        existing.last_sent_at = now
        existing.expires_at = now + timedelta(seconds=settings.auth_otp_ttl_seconds)
        if user_id is not None:
            existing.user_id = user_id
        # Preserve attempts_used intentionally on resend!
        db.flush()
        delivery = send_sms_otp(destination_normalized, purpose, code)
        return existing, delivery

    challenge_id = uuid.uuid4().hex
    code = generate_otp_code()
    ip = request.client.host if (request and request.client) else None
    challenge = OtpChallenge(
        id=challenge_id,
        user_id=user_id,
        purpose=purpose,
        destination_normalized=destination_normalized,
        code_digest=hash_auth_otp_code(challenge_id, purpose, code),
        attempts_used=0,
        max_attempts=settings.auth_otp_max_attempts,
        resend_count=0,
        last_sent_at=now,
        expires_at=now + timedelta(seconds=settings.auth_otp_ttl_seconds),
        ip_hash=hash_ip(ip) if ip else None,
        created_at=now,
    )
    db.add(challenge)
    db.flush()
    delivery = send_sms_otp(destination_normalized, purpose, code)
    return challenge, delivery


def verify_otp_challenge(
    db: Session,
    *,
    destination_normalized: str,
    purpose: str,
    candidate_code: str,
) -> OtpChallenge:
    """Verify a single-use, purpose-scoped OTP challenge with persistent attempt budget."""
    now = utcnow()
    challenge = db.scalar(
        select(OtpChallenge)
        .where(
            OtpChallenge.destination_normalized == destination_normalized,
            OtpChallenge.purpose == purpose,
            OtpChallenge.consumed_at.is_(None),
        )
        .order_by(OtpChallenge.created_at.desc())
        .with_for_update()
    )
    if challenge is None:
        raise HTTPException(400, "Invalid or expired verification code.")
    if challenge.expires_at <= now:
        raise HTTPException(400, "Verification code has expired. Request a new code.")
    if challenge.attempts_used >= challenge.max_attempts:
        raise HTTPException(429, "Maximum verification attempts reached. Wait for a new code window.")

    if not verify_auth_otp_digest(challenge.id, purpose, candidate_code, challenge.code_digest):
        challenge.attempts_used += 1
        db.commit()
        if challenge.attempts_used >= challenge.max_attempts:
            raise HTTPException(429, "Maximum verification attempts reached. Wait for a new code window.")
        raise HTTPException(400, "Invalid or expired verification code.")

    challenge.consumed_at = now
    db.flush()
    return challenge


# --- Admin TOTP MFA (pyotp + encrypted secret + single-use recovery codes) ---

def generate_totp_enrollment(db: Session, user: User) -> tuple[str, str, list[str]]:
    """Generate a new TOTP secret, otpauth URI, and 8 single-use recovery codes."""
    secret = pyotp.random_base32()
    user.mfa_secret_encrypted = encrypt_mfa_secret(secret)
    user.mfa_enabled = False
    user.mfa_enrolled_at = None

    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user.id))
    plain_codes: list[str] = []
    for _ in range(8):
        code = f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
        plain_codes.append(code)
        db.add(MfaRecoveryCode(user_id=user.id, code_hash=hash_opaque_token(code)))
    db.flush()

    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="OneCart OMS Admin")
    return secret, uri, plain_codes


def verify_user_totp(user: User, code: str) -> bool:
    """Verify a 6-digit TOTP code against the user's encrypted secret."""
    if not user.mfa_secret_encrypted:
        return False
    secret = decrypt_mfa_secret(user.mfa_secret_encrypted)
    clean = code.strip().replace(" ", "")
    if not clean.isdigit() or len(clean) != 6:
        return False
    return pyotp.TOTP(secret).verify(clean, valid_window=1)


def consume_recovery_code(db: Session, user: User, raw_code: str) -> bool:
    """Consume a single-use Admin MFA recovery code if valid and unused."""
    normalized = raw_code.strip().upper()
    code_hash = hash_opaque_token(normalized)
    row = db.scalar(
        select(MfaRecoveryCode)
        .where(
            MfaRecoveryCode.user_id == user.id,
            MfaRecoveryCode.code_hash == code_hash,
            MfaRecoveryCode.used_at.is_(None),
        )
        .with_for_update()
    )
    if row is None:
        return False
    row.used_at = utcnow()
    db.flush()
    return True
