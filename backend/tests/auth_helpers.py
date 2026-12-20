"""Shared test helper that completes mandatory Admin TOTP MFA enrollment/verification."""

from __future__ import annotations

from fastapi.testclient import TestClient
import pyotp
from sqlalchemy import select

from app.db import get_session_factory
from app.models import User
from app.security import decrypt_mfa_secret


def login_with_mfa(client: TestClient, email: str, password: str = "onecart-pass") -> dict:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    hdr = {"Authorization": f"Bearer {data['access_token']}"}
    if data.get("mfa_enrollment_required"):
        enroll = client.post("/api/v1/auth/admin/mfa/enroll", headers=hdr)
        assert enroll.status_code == 200, enroll.text
        secret = enroll.json()["secret"]
        code = pyotp.TOTP(secret).now()
        confirm = client.post("/api/v1/auth/admin/mfa/confirm", headers=hdr, json={"code": code})
        assert confirm.status_code == 200, confirm.text
        return confirm.json()
    if data.get("mfa_required"):
        with get_session_factory()() as db:
            user = db.scalar(select(User).where(User.email == email))
            assert user is not None and user.mfa_secret_encrypted
            secret = decrypt_mfa_secret(user.mfa_secret_encrypted)
        code = pyotp.TOTP(secret).now()
        verify = client.post("/api/v1/auth/admin/mfa/verify", headers=hdr, json={"code": code})
        assert verify.status_code == 200, verify.text
        return verify.json()
    return data
