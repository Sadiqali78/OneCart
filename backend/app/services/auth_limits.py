"""Shared database counters bounding sign-in, OTP request, resend, and verify attempts across instances."""
from __future__ import annotations

import hashlib
from datetime import timedelta

from fastapi import HTTPException, Request
from sqlalchemy import case, delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import AuthRateLimit, utcnow


def _increment_scope(db: Session, scope: str, maximum: int, window_seconds: int) -> bool:
    now = utcnow()
    cutoff = now - timedelta(seconds=window_seconds)
    key = hashlib.sha256(scope.encode("utf-8")).hexdigest()
    expired = AuthRateLimit.window_started <= cutoff
    statement = insert(AuthRateLimit).values(key=key, attempts=1, window_started=now)
    count = db.scalar(
        statement.on_conflict_do_update(
            index_elements=[AuthRateLimit.key],
            set_={
                "attempts": case((expired, 1), else_=AuthRateLimit.attempts + 1),
                "window_started": case((expired, now), else_=AuthRateLimit.window_started),
            },
        ).returning(AuthRateLimit.attempts)
    )
    return bool(count and count > maximum)


def limit_sign_in(db: Session, request: Request, account: str | None = None) -> None:
    now = utcnow()
    db.execute(delete(AuthRateLimit).where(AuthRateLimit.window_started < now - timedelta(hours=1)))
    blocked = _increment_scope(
        db, f"ip:{request.client.host if request.client else 'unknown'}", 60, 300
    )
    if account:
        blocked |= _increment_scope(db, f"account:{account.strip().lower()}", 10, 300)
    db.commit()
    if blocked:
        raise HTTPException(
            429,
            "Too many sign-in attempts. Try again in five minutes.",
            headers={"Retry-After": "300"},
        )


def limit_otp_request(db: Session, request: Request, purpose: str, destination: str) -> None:
    now = utcnow()
    db.execute(delete(AuthRateLimit).where(AuthRateLimit.window_started < now - timedelta(hours=1)))
    ip = request.client.host if request.client else "unknown"
    blocked = _increment_scope(db, f"otp_req_ip:{purpose}:{ip}", 30, 300)
    blocked |= _increment_scope(db, f"otp_req_dest:{purpose}:{destination.strip().lower()}", 5, 300)
    db.commit()
    if blocked:
        raise HTTPException(
            429,
            "Too many verification code requests. Please wait before trying again.",
            headers={"Retry-After": "300"},
        )


def limit_otp_verify(db: Session, request: Request, purpose: str, destination: str) -> None:
    now = utcnow()
    db.execute(delete(AuthRateLimit).where(AuthRateLimit.window_started < now - timedelta(hours=1)))
    ip = request.client.host if request.client else "unknown"
    blocked = _increment_scope(db, f"otp_ver_ip:{purpose}:{ip}", 30, 300)
    blocked |= _increment_scope(db, f"otp_ver_dest:{purpose}:{destination.strip().lower()}", 10, 300)
    db.commit()
    if blocked:
        raise HTTPException(
            429,
            "Too many verification attempts. Please wait before trying again.",
            headers={"Retry-After": "300"},
        )
