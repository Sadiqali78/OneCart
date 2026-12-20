"""Firebase-managed Google and phone identity, verified on every API request."""
import os
import re
from functools import lru_cache
from threading import Lock

from fastapi import HTTPException

_initialization_lock = Lock()


@lru_cache(maxsize=1)
def firebase_app():
    project = os.getenv("FIREBASE_PROJECT_ID", "").strip()
    if not project:
        raise HTTPException(503, "Google and mobile sign-in are not configured yet")
    # SDK uses Application Default Credentials; never accept a client-supplied project.
    try:
        import firebase_admin
    except ImportError as exc:
        raise HTTPException(503, "Sign-in service setup is incomplete") from exc
    with _initialization_lock:
        try:
            return firebase_admin.get_app("onecart-auth")
        except ValueError:
            return firebase_admin.initialize_app(options={"projectId": project}, name="onecart-auth")


def verified_identity(token: str) -> dict:
    app = firebase_app()
    from firebase_admin import auth
    try:
        claims = auth.verify_id_token(token, app=app, check_revoked=True)
    except (auth.InvalidIdTokenError, auth.UserDisabledError, ValueError) as exc:
        raise HTTPException(401, "Your sign-in has expired. Please sign in again.") from exc
    except Exception as exc:
        raise HTTPException(503, "Sign-in verification is temporarily unavailable") from exc
    provider = claims.get("firebase", {}).get("sign_in_provider")
    if provider == "google.com":
        if claims.get("email_verified") is not True or not claims.get("email"):
            raise HTTPException(401, "A verified Google email is required")
    elif provider == "phone":
        if not re.fullmatch(r"\+[1-9]\d{7,14}", claims.get("phone_number", "")):
            raise HTTPException(401, "A verified mobile number is required")
    else:
        raise HTTPException(401, "Use Google or mobile OTP sign-in")
    if not isinstance(claims.get("uid"), str) or not 1 <= len(claims["uid"]) <= 128:
        raise HTTPException(401, "Invalid customer identity")
    return claims
