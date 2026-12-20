"""Comprehensive security, session, MFA, OTP, RBAC, and concurrency tests for OneCart OMS."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
import uuid

from fastapi.testclient import TestClient
import pyotp
import pytest
from sqlalchemy import delete, func, select

os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://onecart:onecart@localhost:5432/onecart_oms_test",
)
os.environ["ALLOW_TEST_PAYMENT_FIXTURES"] = "true"
os.environ["ALLOW_SIMULATED_SMS"] = "true"
os.environ["REQUIRE_ADMIN_MFA"] = "true"
os.environ["JWT_EXPIRE_MINUTES"] = "15"
os.environ["AUTH_COOKIE_SECURE"] = "false"  # TestClient uses http://testserver

from app.config import get_settings
from app.db import Base, get_engine, get_session_factory
from app.main import app
from app.models import (
    AccountStatus,
    AuthAuditLog,
    AuthRateLimit,
    AuthSession,
    CourierOffer,
    CourierOfferStatus,
    MfaRecoveryCode,
    Order,
    OrderStatus,
    OtpChallenge,
    OtpPurpose,
    PushDevice,
    SessionStatus,
    User,
    UserRole,
    utcnow,
)
from app.security import verify_password
from app.seed import ensure_seed_data
from app.services.auth_service import enable_test_sms_sink


def _reset_rate_limits() -> None:
    db = get_session_factory()()
    try:
        db.execute(delete(AuthRateLimit))
        db.commit()
    finally:
        db.close()


@pytest.fixture()
def secure_env():
    get_settings.cache_clear()
    engine = get_engine()
    Base.metadata.create_all(engine)
    sms_sink: list[dict[str, str]] = []
    enable_test_sms_sink(sms_sink)
    db = get_session_factory()()
    try:
        ensure_seed_data(db)
        # Clear previous test rate limits and reset admin MFA state cleanly.
        db.execute(delete(AuthRateLimit))
        db.execute(delete(OtpChallenge))
        db.execute(delete(PushDevice))
        db.execute(delete(AuthSession))
        db.execute(delete(MfaRecoveryCode))
        admin_user = db.scalar(select(User).where(User.email == "admin@onecart.local"))
        if admin_user:
            admin_user.mfa_enabled = False
            admin_user.mfa_secret_encrypted = None
            admin_user.mfa_enrolled_at = None
        for email in ("courier1@onecart.local", "courier2@onecart.local"):
            u = db.scalar(select(User).where(User.email == email))
            if u:
                u.account_status = AccountStatus.ACTIVE
                u.suspended_at = None
                u.suspended_reason = None
                u.is_available = True
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        yield client, sms_sink

    enable_test_sms_sink(None)


def _enroll_and_login_admin(client: TestClient) -> tuple[dict[str, str], str, list[str]]:
    """Log in admin over cookie session, complete mandatory TOTP MFA enrollment, return (csrf_headers, totp_secret, recovery_codes)."""
    r1 = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@onecart.local", "password": "onecart-pass", "client_type": "admin_web"},
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["mfa_enrollment_required"] is True
    assert d1["refresh_token"] is None  # Refresh token is in HttpOnly cookie, not JSON!
    csrf = d1["csrf_token"]
    assert csrf

    # Before completing MFA enrollment, admin ops endpoint MUST return 403!
    blocked = client.get("/api/v1/admin/overview")
    assert blocked.status_code == 403

    # Start enrollment (CSRF required on cookie POST!)
    no_csrf = client.post("/api/v1/auth/admin/mfa/enroll")
    assert no_csrf.status_code == 403
    enroll = client.post("/api/v1/auth/admin/mfa/enroll", headers={"X-CSRF-Token": csrf})
    assert enroll.status_code == 200, enroll.text
    secret = enroll.json()["secret"]
    recovery_codes = enroll.json()["recovery_codes"]
    assert len(recovery_codes) == 8

    # Confirm with valid TOTP code
    bad = client.post("/api/v1/auth/admin/mfa/confirm", json={"code": "000000"}, headers={"X-CSRF-Token": csrf})
    assert bad.status_code == 400
    good_code = pyotp.TOTP(secret).now()
    confirm = client.post("/api/v1/auth/admin/mfa/confirm", json={"code": good_code}, headers={"X-CSRF-Token": csrf})
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["mfa_required"] is False
    assert confirm.json()["mfa_enrollment_required"] is False
    return {"X-CSRF-Token": csrf}, secret, recovery_codes


def test_all_roles_signin_argon2id_and_admin_mfa_recovery(secure_env):
    client, sms = secure_env

    # 1. Customer SMS OTP sign-up / sign-in with phone normalization & server-assigned role
    req1 = client.post(
        "/api/v1/auth/otp/request",
        json={"phone": "+91 98765 43210", "purpose": "CUSTOMER_SIGNUP"},
    )
    assert req1.status_code == 200
    assert "code" not in req1.json()  # OTP never returned in API response!
    assert len(sms) == 1
    assert sms[0]["to"] == "+919876543210"
    otp_code = sms[0]["code"]

    # Attempt client-supplied role escalation -> server ignores it and assigns customer.
    ver1 = client.post(
        "/api/v1/auth/customer/otp/verify",
        json={"phone": "9876543210", "code": otp_code, "full_name": "Test User", "role": "admin"},
    )
    assert ver1.status_code == 200, ver1.text
    assert ver1.json()["user"]["role"] == "customer"
    assert ver1.json()["user"]["phone_verified"] is True

    # Customer cannot access Admin endpoints.
    cust_hdr = {"Authorization": f"Bearer {ver1.json()['access_token']}"}
    assert client.get("/api/v1/admin/overview", headers=cust_hdr).status_code == 403

    # 2. Verify access tokens are short-lived (<= 15 minutes when JWT_EXPIRE_MINUTES=15)
    assert ver1.json()["expires_in"] is not None and ver1.json()["expires_in"] <= 900
    cur = client.post("/api/v1/auth/login", json={"email": "courier1@onecart.local", "password": "onecart-pass"})
    assert cur.status_code == 200
    assert cur.json()["user"]["role"] == "courier"
    db = get_session_factory()()
    try:
        u = db.scalar(select(User).where(User.email == "courier1@onecart.local"))
        assert u is not None and u.password_hash.startswith("$argon2id$")
        assert verify_password("onecart-pass", u.password_hash)
    finally:
        db.close()

    # 3. Admin mandatory MFA enrollment + cookie session + CSRF + recovery reset.
    csrf_hdr, secret, recovery_codes = _enroll_and_login_admin(client)
    assert client.get("/api/v1/admin/overview").status_code == 200

    # Recovery code resets MFA and requires re-enrollment (auditable).
    rec = client.post(
        "/api/v1/auth/admin/mfa/recover",
        json={"email": "admin@onecart.local", "password": "onecart-pass", "recovery_code": recovery_codes[0]},
    )
    assert rec.status_code == 200, rec.text
    assert rec.json()["mfa_enrollment_required"] is True
    assert client.get("/api/v1/admin/overview").status_code == 403

    # Reusing the same recovery code MUST fail!
    rec_reuse = client.post(
        "/api/v1/auth/admin/mfa/recover",
        json={"email": "admin@onecart.local", "password": "onecart-pass", "recovery_code": recovery_codes[0]},
    )
    assert rec_reuse.status_code == 401

    db = get_session_factory()()
    try:
        audit_types = {r.event_type for r in db.scalars(select(AuthAuditLog))}
        assert "ADMIN_MFA_ENROLLED" in audit_types
        assert "ADMIN_MFA_RECOVERY_RESET" in audit_types
    finally:
        db.close()


def test_otp_wrong_expired_reused_resend_preserves_budget_and_rate_limits(secure_env):
    client, sms = secure_env
    phone = f"+9199000{uuid.uuid4().int % 100000:05d}"

    # Generic anti-enumeration password reset response
    pr1 = client.post("/api/v1/auth/password/reset/request", json={"email": "exists@example.com"})
    pr2 = client.post("/api/v1/auth/password/reset/request", json={"email": "nobody@example.com"})
    assert pr1.status_code == pr2.status_code == 200
    assert pr1.json() == pr2.json()

    # Request OTP
    r = client.post("/api/v1/auth/otp/request", json={"phone": phone, "purpose": "CUSTOMER_LOGIN"})
    assert r.status_code == 200
    code = sms[-1]["code"]

    # Wrong code consumes attempt budget (do 3 wrong attempts)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(3):
        bad = client.post("/api/v1/auth/customer/otp/verify", json={"phone": phone, "code": wrong})
        assert bad.status_code == 400

    # Immediate resend blocked by cooldown (429)
    early = client.post("/api/v1/auth/otp/request", json={"phone": phone, "purpose": "CUSTOMER_LOGIN", "resend": True})
    assert early.status_code == 429

    # Backdate last_sent_at to bypass cooldown and resend -> MUST preserve attempts_used == 3!
    db = get_session_factory()()
    try:
        ch = db.scalar(select(OtpChallenge).where(OtpChallenge.destination_normalized == phone))
        assert ch is not None and ch.attempts_used == 3
        ch.last_sent_at = utcnow() - timedelta(seconds=60)
        db.commit()
    finally:
        db.close()

    resend = client.post("/api/v1/auth/otp/request", json={"phone": phone, "purpose": "CUSTOMER_LOGIN", "resend": True})
    assert resend.status_code == 200
    new_code = sms[-1]["code"]
    db = get_session_factory()()
    try:
        ch = db.scalar(select(OtpChallenge).where(OtpChallenge.destination_normalized == phone))
        assert ch is not None and ch.attempts_used == 3  # Attempt budget preserved!
        assert ch.resend_count == 1
    finally:
        db.close()

    # 2 more wrong attempts exhaust the 5-attempt budget -> 429!
    wrong2 = "000000" if new_code != "000000" else "111111"
    assert client.post("/api/v1/auth/customer/otp/verify", json={"phone": phone, "code": wrong2}).status_code == 400
    assert client.post("/api/v1/auth/customer/otp/verify", json={"phone": phone, "code": wrong2}).status_code == 429
    # Even the real code is rejected after budget exhaustion
    assert client.post("/api/v1/auth/customer/otp/verify", json={"phone": phone, "code": new_code}).status_code == 429

    # Expired OTP rejected
    phone2 = f"+9199111{uuid.uuid4().int % 100000:05d}"
    assert client.post("/api/v1/auth/otp/request", json={"phone": phone2, "purpose": "CUSTOMER_LOGIN"}).status_code == 200
    code2 = sms[-1]["code"]
    db = get_session_factory()()
    try:
        ch2 = db.scalar(select(OtpChallenge).where(OtpChallenge.destination_normalized == phone2))
        ch2.expires_at = utcnow() - timedelta(seconds=10)
        db.commit()
    finally:
        db.close()
    exp = client.post("/api/v1/auth/customer/otp/verify", json={"phone": phone2, "code": code2})
    assert exp.status_code == 400 and "expired" in exp.json()["detail"].lower()

    # Valid OTP consumed once; reuse rejected
    phone3 = f"+9199222{uuid.uuid4().int % 100000:05d}"
    assert client.post("/api/v1/auth/otp/request", json={"phone": phone3, "purpose": "CUSTOMER_LOGIN"}).status_code == 200
    code3 = sms[-1]["code"]
    assert client.post("/api/v1/auth/customer/otp/verify", json={"phone": phone3, "code": code3}).status_code == 200
    assert client.post("/api/v1/auth/customer/otp/verify", json={"phone": phone3, "code": code3}).status_code == 400


def test_single_active_session_concurrency_and_old_device_rejection(secure_env):
    client, _ = secure_env

    # Device A logs in & registers push token
    a = client.post("/api/v1/auth/login", json={"email": "customer1@onecart.local", "password": "onecart-pass", "device_id": "dev-A"})
    assert a.status_code == 200
    a_tok, a_ref = a.json()["access_token"], a.json()["refresh_token"]
    assert client.put("/api/v1/notifications/devices", headers={"Authorization": f"Bearer {a_tok}"}, json={"token": "fcm-token-device-A-12345"}).status_code == 200

    # Device B logs in -> immediately supersedes Device A & wipes Device A push token
    b = client.post("/api/v1/auth/login", json={"email": "customer1@onecart.local", "password": "onecart-pass", "device_id": "dev-B"})
    assert b.status_code == 200
    b_tok = b.json()["access_token"]

    old_me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {a_tok}"})
    assert old_me.status_code == 401
    assert old_me.headers.get("X-Auth-Reason") == "SESSION_SUPERSEDED"

    old_ref = client.post("/api/v1/auth/refresh", json={"refresh_token": a_ref})
    assert old_ref.status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {b_tok}"}).status_code == 200

    # Old device push token must be deleted!
    db = get_session_factory()()
    try:
        assert db.scalar(select(PushDevice).where(PushDevice.token == "fcm-token-device-A-12345")) is None
    finally:
        db.close()

    # Two simultaneous logins -> EXACTLY ONE active session left in PostgreSQL!
    def _do_login(idx: int) -> int:
        with TestClient(app) as tc:
            res = tc.post(
                "/api/v1/auth/login",
                json={"email": "customer1@onecart.local", "password": "onecart-pass", "device_id": f"race-{idx}"},
            )
            return res.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(_do_login, [1, 2]))
    assert all(s == 200 for s in statuses), statuses

    db = get_session_factory()()
    try:
        cust = db.scalar(select(User).where(User.email == "customer1@onecart.local"))
        active_count = db.scalar(
            select(func.count()).select_from(AuthSession).where(
                AuthSession.user_id == cust.id,
                AuthSession.status == SessionStatus.ACTIVE,
            )
        )
        assert active_count == 1
    finally:
        db.close()


def test_rbac_cross_order_suspension_resume_and_login_otp_rejected_by_delivery(secure_env):
    client, sms = secure_env

    # Admin enrolls MFA & logs in
    csrf_hdr, _, _ = _enroll_and_login_admin(client)

    # Customer1 & Customer2 sign in
    c1 = client.post("/api/v1/auth/login", json={"email": "customer1@onecart.local", "password": "onecart-pass"}).json()
    c1_hdr = {"Authorization": f"Bearer {c1['access_token']}"}
    c2 = client.post("/api/v1/auth/login", json={"email": "customer2@onecart.local", "password": "onecart-pass"}).json()
    c2_hdr = {"Authorization": f"Bearer {c2['access_token']}"}

    # Customer1 places order (Coimbatore, single store)
    shops = client.get("/api/v1/catalog/shops", headers=c1_hdr).json()
    inv_id = shops[0]["items"][0]["inventory_id"]
    order_res = client.post(
        "/api/v1/orders/checkout",
        headers={**c1_hdr, "Idempotency-Key": uuid.uuid4().hex},
        json={
            "pricing_mode": "AFTER_COLLECTION",
            "delivery_pin": "641002",
            "delivery_address": "128 DB Road, RS Puram, Coimbatore",
            "delivery_lat": 11.0168,
            "delivery_lng": 76.9558,
            "items": [{"inventory_id": inv_id, "quantity": 1}],
        },
    )
    assert order_res.status_code == 201, order_res.text
    order_id = order_res.json()["id"]

    # Cross-order access denied for Customer2
    assert client.get(f"/api/v1/orders/{order_id}", headers=c2_hdr).status_code == 403
    # Customer cannot access Admin endpoints or Courier wallet
    assert client.get("/api/v1/admin/overview", headers=c1_hdr).status_code == 403
    assert client.get("/api/v1/courier/wallet", headers=c1_hdr).status_code == 403

    # Courier1 logs in & Admin assigns order directly
    r1 = client.post("/api/v1/auth/login", json={"email": "courier1@onecart.local", "password": "onecart-pass"}).json()
    r1_hdr = {"Authorization": f"Bearer {r1['access_token']}"}
    courier1_id = r1["user"]["id"]

    assign = client.post(
        f"/api/v1/admin/orders/{order_id}/assign-courier",
        headers=csrf_hdr,
        json={"courier_id": courier1_id, "force": True, "auto_accept": True},
    )
    assert assign.status_code == 200, assign.text

    # Courier1 re-logs in -> resumes exact same active order!
    r1_new = client.post("/api/v1/auth/login", json={"email": "courier1@onecart.local", "password": "onecart-pass"}).json()
    r1_new_hdr = {"Authorization": f"Bearer {r1_new['access_token']}"}
    ws = client.get("/api/v1/courier/workspace", headers=r1_new_hdr)
    assert ws.status_code == 200
    assert ws.json()["active_order"]["id"] == order_id

    # Old Courier1 session immediately rejected on wallet & tracking endpoints!
    now_iso = utcnow().isoformat()
    assert client.get("/api/v1/courier/wallet", headers=r1_hdr).status_code == 401
    assert client.post(
        f"/api/v1/courier/orders/{order_id}/location",
        headers=r1_hdr,
        json={"lat": 11.01, "lng": 76.95, "seq": 1, "recorded_at": now_iso},
    ).status_code == 401

    # Courier2 cannot touch Courier1's assigned order
    r2 = client.post("/api/v1/auth/login", json={"email": "courier2@onecart.local", "password": "onecart-pass"}).json()
    r2_hdr = {"Authorization": f"Bearer {r2['access_token']}"}
    assert client.post(
        f"/api/v1/courier/orders/{order_id}/location",
        headers=r2_hdr,
        json={"lat": 11.01, "lng": 76.95, "seq": 1, "recorded_at": now_iso},
    ).status_code == 403

    # Login OTP MUST be rejected by delivery OTP verification endpoint!
    login_phone = f"+9199333{uuid.uuid4().int % 100000:05d}"
    assert client.post("/api/v1/auth/otp/request", json={"phone": login_phone, "purpose": "CUSTOMER_LOGIN"}).status_code == 200
    login_otp_code = sms[-1]["code"]
    bad_delivery = client.post(
        f"/api/v1/courier/orders/{order_id}/otp/verify",
        headers=r1_new_hdr,
        json={"otp": login_otp_code},
    )
    assert bad_delivery.status_code in {400, 409}

    # Suspend Courier1 -> immediate revocation WITHOUT corrupting or releasing the active order!
    susp = client.post(
        f"/api/v1/admin/users/{courier1_id}/status",
        headers=csrf_hdr,
        json={"account_status": "SUSPENDED", "reason": "Safety review"},
    )
    assert susp.status_code == 200
    assert client.get("/api/v1/courier/workspace", headers=r1_new_hdr).status_code == 401
    assert client.get("/api/v1/courier/wallet", headers=r1_new_hdr).status_code == 401
    assert client.post(
        "/api/v1/auth/login",
        json={"email": "courier1@onecart.local", "password": "onecart-pass"},
    ).status_code == 403

    # Order stays intact and still assigned to courier1!
    ord_check = client.get(f"/api/v1/orders/{order_id}", headers=c1_hdr)
    assert ord_check.status_code == 200
    assert ord_check.json()["status"] == OrderStatus.COURIER_ACCEPTED
    assert ord_check.json()["courier_id"] == courier1_id

    # Verify suspension recorded in audit logs
    logs = client.get("/api/v1/admin/audit-logs")
    assert logs.status_code == 200
    assert any(l["event_type"] == "ACCOUNT_SUSPENDED" and l["target_user_id"] == courier1_id for l in logs.json())
