"""Verify provider policy using a stub of the SDK boundary, without credentials."""
import sys
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from app.services import identity


@pytest.mark.parametrize("provider,verified,phone,accepted", [
    ("google.com", True, None, True),
    ("google.com", False, None, False),
    ("phone", False, "+919876543210", True),
    ("phone", False, "9876543210", False),
    ("password", True, None, False),
    ("anonymous", False, None, False),
])
def test_only_verified_google_or_phone_identity(monkeypatch, provider, verified, phone, accepted):
    calls = []
    class InvalidToken(Exception):
        pass
    def verify(token, **kwargs):
        calls.append(kwargs)
        return {"uid": "fixture-uid", "firebase": {"sign_in_provider": provider},
                "email": "customer@example.test", "email_verified": verified, "phone_number": phone}
    sdk = SimpleNamespace(verify_id_token=verify, InvalidIdTokenError=InvalidToken, UserDisabledError=InvalidToken)
    monkeypatch.setitem(sys.modules, "firebase_admin", SimpleNamespace(auth=sdk))
    monkeypatch.setattr(identity, "firebase_app", lambda: "configured-server-project")
    if accepted:
        assert identity.verified_identity("fixture-token")["uid"] == "fixture-uid"
    else:
        with pytest.raises(HTTPException) as error:
            identity.verified_identity("fixture-token")
        assert error.value.status_code == 401
    assert calls == [{"app": "configured-server-project", "check_revoked": True}]
