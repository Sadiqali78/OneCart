"""Authentication, Argon2id, PyJWT, Fernet MFA crypto, RBAC, cookies/CSRF, and OTP helpers."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from typing import Callable

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
import phonenumbers
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import AccountStatus, AuthSession, SessionStatus, User, UserRole, utcnow

_bearer_scheme = HTTPBearer(auto_error=False)
_argon2 = PasswordHasher()

JWT_ISSUER = "onecart-oms"
JWT_AUDIENCE = "onecart-oms-clients"
ADMIN_ACCESS_COOKIE = "onecart_admin_access"
ADMIN_REFRESH_COOKIE = "onecart_admin_refresh"
ADMIN_CSRF_COOKIE = "onecart_admin_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def hash_password(password: str) -> str:
    """Hash a password using Argon2id (via argon2-cffi)."""
    return _argon2.hash(password)


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against Argon2id or legacy PBKDF2-SHA256 hash."""
    if not stored_hash or stored_hash == "external-auth-only":
        return False
    if stored_hash.startswith("$argon2"):
        try:
            return _argon2.verify(stored_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False
    # Backwards compatibility for pre-migration PBKDF2-SHA256 hashes (upgraded on next login).
    parts = stored_hash.split("$")
    if len(parts) == 3 and parts[0] == "pbkdf2_sha256":
        _, salt, expected_hex = parts
        actual_hex = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt.encode("ascii"), 120_000
        ).hex()
        return hmac.compare_digest(actual_hex, expected_hex)
    return False


def password_needs_rehash(stored_hash: str) -> bool:
    """Return True if a stored hash should be upgraded to current Argon2id parameters."""
    if not stored_hash.startswith("$argon2"):
        return True
    try:
        return _argon2.check_needs_rehash(stored_hash)
    except InvalidHashError:
        return True


def normalize_phone(raw_phone: str, default_region: str = "IN") -> str:
    """Normalize a phone number to strict E.164 format using phonenumbers."""
    cleaned = (raw_phone or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Enter a valid mobile number with country code.")
    try:
        parsed = phonenumbers.parse(cleaned, default_region)
    except phonenumbers.NumberParseException as exc:
        raise HTTPException(status_code=400, detail="Enter a valid mobile number with country code.") from exc
    if not phonenumbers.is_valid_number(parsed):
        raise HTTPException(status_code=400, detail="Enter a valid mobile number with country code.")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def hash_opaque_token(token: str) -> str:
    """Create a SHA-256 hex digest for storing refresh tokens, CSRF tokens, or recovery codes."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_ip(ip: str | None) -> str:
    """Keyed hash of client IP address for rate-limiting and audit logs without storing raw IPs."""
    secret = get_settings().jwt_secret.encode("utf-8")
    return hmac.new(secret, (ip or "unknown").encode("utf-8"), hashlib.sha256).hexdigest()


def _mfa_fernet() -> Fernet:
    """Derive/load the Fernet cipher for encrypting Admin TOTP secrets at rest."""
    settings = get_settings()
    if settings.mfa_encryption_key:
        return Fernet(settings.mfa_encryption_key.encode("utf-8"))
    # Deterministic dev-only derivation from OTP_SECRET when MFA_ENCRYPTION_KEY is unset.
    key_bytes = hashlib.sha256(f"mfa-key:{settings.otp_secret}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key_bytes))


def encrypt_mfa_secret(secret: str) -> str:
    """Encrypt a base32 TOTP secret at rest using Fernet."""
    return _mfa_fernet().encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_mfa_secret(ciphertext: str) -> str:
    """Decrypt a base32 TOTP secret using Fernet."""
    try:
        return _mfa_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise HTTPException(status_code=500, detail="MFA secret could not be read.") from exc


def create_access_token(
    user: User,
    *,
    session_id: str,
    mfa_verified: bool = False,
    mfa_enrollment_required: bool = False,
    expires_minutes: int | None = None,
) -> str:
    """Create a short-lived signed HS256 JWT bound to a server-side AuthSession."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    ttl = expires_minutes if expires_minutes is not None else settings.jwt_expire_minutes
    payload = {
        "sub": str(user.id),
        "sid": session_id,
        "jti": secrets.token_hex(12),
        "role": user.role,
        "typ": "access",
        "mfa": mfa_verified,
        "mfa_req": mfa_enrollment_required,
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    """Validate and decode an HS256 access JWT via PyJWT."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            audience=JWT_AUDIENCE,
            issuer=JWT_ISSUER,
            options={"require": ["sub", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid access token") from exc
    if payload.get("typ") not in {None, "access"}:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")
    return payload


def _extract_token_and_source(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> tuple[str, str]:
    """Return (raw_token, 'bearer' | 'cookie') without accepting credentials from URLs."""
    if credentials is not None and credentials.scheme.lower() == "bearer" and credentials.credentials:
        return credentials.credentials, "bearer"
    cookie_tok = request.cookies.get(ADMIN_ACCESS_COOKIE)
    if cookie_tok:
        return cookie_tok, "cookie"
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")


def _verify_csrf_if_cookie(request: Request, auth_session: AuthSession) -> None:
    """Enforce double-submit CSRF token on state-changing requests authenticated by cookies."""
    if request.method.upper() not in UNSAFE_METHODS:
        return
    csrf_header = (request.headers.get(CSRF_HEADER_NAME) or "").strip()
    if not csrf_header or not auth_session.csrf_token_hash:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing CSRF token")
    if not hmac.compare_digest(hash_opaque_token(csrf_header), auth_session.csrf_token_hash):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid CSRF token")


def _resolve_authenticated_context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    db: Session,
    *,
    allow_mfa_pending: bool = False,
) -> tuple[User, AuthSession | None]:
    raw_token, source = _extract_token_and_source(request, credentials)
    if raw_token.startswith("firebase:"):
        from app.services.identity import verified_identity
        claims = verified_identity(raw_token.removeprefix("firebase:"))
        user = db.scalar(select(User).where(User.firebase_uid == claims["uid"], User.role == UserRole.CUSTOMER))
        if user is None:
            raise HTTPException(401, "Sign in to create your customer profile")
        if user.account_status == AccountStatus.SUSPENDED:
            raise HTTPException(401, "Account suspended. Contact support.")
        return user, None

    payload = decode_access_token(raw_token)
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token subject") from exc

    session_id = payload.get("sid")
    if not isinstance(session_id, str) or not session_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired. Please sign in again.")

    auth_session = db.get(AuthSession, session_id)
    now = utcnow()
    if auth_session is None or auth_session.user_id != user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session invalid. Please sign in again.")
    if auth_session.status != SessionStatus.ACTIVE or auth_session.revoked_at is not None:
        if auth_session.revoked_reason == "SUPERSEDED":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Your session was ended because your account signed in on another device.",
                headers={"X-Auth-Reason": "SESSION_SUPERSEDED"},
            )
        if auth_session.revoked_reason == "SUSPENDED":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Your account has been suspended. Please contact support.",
                headers={"X-Auth-Reason": "ACCOUNT_SUSPENDED"},
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session has expired or been revoked. Please sign in again.",
            headers={"X-Auth-Reason": "SESSION_REVOKED"},
        )
    if auth_session.expires_at <= now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired. Please sign in again.")

    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if user.account_status == AccountStatus.SUSPENDED:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your account has been suspended. Please contact support.",
            headers={"X-Auth-Reason": "ACCOUNT_SUSPENDED"},
        )

    if source == "cookie":
        _verify_csrf_if_cookie(request, auth_session)

    if not allow_mfa_pending and user.role == UserRole.ADMIN and (
        auth_session.mfa_enrollment_required or not auth_session.mfa_verified
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin MFA enrollment and verification required before accessing operations.",
            headers={"X-Auth-Reason": "MFA_REQUIRED"},
        )

    auth_session.last_seen_at = now
    request.state.auth_session = auth_session
    request.state.auth_source = source
    return user, auth_session


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Resolve and validate the authenticated User and active server-side session."""
    user, _ = _resolve_authenticated_context(request, credentials, db, allow_mfa_pending=False)
    return user


def get_current_user_allow_mfa_pending(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Resolve user for MFA enrollment/verification endpoints only."""
    user, _ = _resolve_authenticated_context(request, credentials, db, allow_mfa_pending=True)
    return user


def get_current_session(request: Request) -> AuthSession | None:
    """Return the validated AuthSession attached by get_current_user."""
    return getattr(request.state, "auth_session", None)


def require_role(*roles: str) -> Callable[[User], User]:
    """Dependency enforcing that the authenticated user holds one of the allowed roles."""
    allowed = set(roles)

    def _dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' is not permitted for this action",
            )
        return user

    return _dependency


def generate_otp_code() -> str:
    """Generate a 6-digit numeric OTP."""
    return f"{secrets.randbelow(900000) + 100000:06d}"


def hash_auth_otp_code(challenge_id: str, purpose: str, code: str) -> str:
    """HMAC-SHA256 digest for login/enrollment/recovery OTPs (domain-separated from delivery OTPs)."""
    secret = get_settings().otp_secret.encode("utf-8")
    return hmac.new(secret, f"auth_otp:{purpose}:{challenge_id}:{code.strip()}".encode("utf-8"), hashlib.sha256).hexdigest()


def verify_auth_otp_digest(challenge_id: str, purpose: str, candidate_code: str, expected_digest: str) -> bool:
    """Constant-time verification for auth OTPs."""
    actual = hash_auth_otp_code(challenge_id, purpose, candidate_code.strip())
    return hmac.compare_digest(actual, expected_digest)


def hash_otp_code(order_id: int, code: str) -> str:
    """Create a salted HMAC-SHA256 digest of the delivery OTP scoped strictly to order_id."""
    secret = get_settings().otp_secret.encode("utf-8")
    return hmac.new(secret, f"delivery_otp:{order_id}:{code}".encode("utf-8"), hashlib.sha256).hexdigest()


def _legacy_hash_otp_code(order_id: int, code: str) -> str:
    secret = get_settings().otp_secret.encode("utf-8")
    return hmac.new(secret, f"{order_id}:{code}".encode("utf-8"), hashlib.sha256).hexdigest()


def verify_otp_digest(order_id: int, candidate_code: str, expected_digest: str) -> bool:
    """Constant-time delivery OTP digest comparison (supports pre-migration orders)."""
    clean = candidate_code.strip()
    if hmac.compare_digest(hash_otp_code(order_id, clean), expected_digest):
        return True
    return hmac.compare_digest(_legacy_hash_otp_code(order_id, clean), expected_digest)


def encrypt_otp_for_customer(order_id: int, code: str) -> str:
    """Authenticated stream cipher for storing customer-retrievable delivery OTP."""
    secret = get_settings().otp_secret.encode("utf-8")
    nonce = secrets.token_bytes(16)
    keystream = hashlib.sha256(secret + nonce + str(order_id).encode("utf-8")).digest()
    raw = code.encode("utf-8")
    cipher = bytes(b ^ keystream[i] for i, b in enumerate(raw))
    tag = hmac.new(secret, nonce + cipher, hashlib.sha256).digest()[:16]
    return _b64url_encode(nonce + cipher + tag)


def decrypt_otp_for_customer(order_id: int, token: str) -> str:
    """Decrypt customer-retrievable delivery OTP after verifying authentication tag."""
    secret = get_settings().otp_secret.encode("utf-8")
    blob = _b64url_decode(token)
    nonce, cipher, tag = blob[:16], blob[16:-16], blob[-16:]
    expected_tag = hmac.new(secret, nonce + cipher, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("OTP ciphertext integrity check failed")
    keystream = hashlib.sha256(secret + nonce + str(order_id).encode("utf-8")).digest()
    raw = bytes(b ^ keystream[i] for i, b in enumerate(cipher))
    return raw.decode("utf-8")


def razorpay_payment_signature(order_id: str, payment_id: str, secret: str) -> str:
    """Compute Razorpay payment signature HMAC-SHA256(order_id|payment_id)."""
    payload = f"{order_id}|{payment_id}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_razorpay_payment_signature(
    provider_order_id: str,
    provider_payment_id: str,
    provided_signature: str,
    secret: str,
) -> bool:
    """Verify Razorpay payment verification signature in constant time."""
    expected = razorpay_payment_signature(provider_order_id, provider_payment_id, secret)
    return hmac.compare_digest(expected, provided_signature.strip())


def razorpay_webhook_signature(raw_body: bytes, webhook_secret: str) -> str:
    """Compute Razorpay webhook HMAC-SHA256 over the raw request body."""
    return hmac.new(webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def verify_razorpay_webhook_signature(
    raw_body: bytes, provided_signature: str, webhook_secret: str
) -> bool:
    """Verify X-Razorpay-Signature header in constant time."""
    expected = razorpay_webhook_signature(raw_body, webhook_secret)
    return hmac.compare_digest(expected, provided_signature.strip())
