"""Targeted QA regression suite covering dispatch concurrency, tracking/OTP edge cases, AI timeout fallback, and payment/wallet replay."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
import os
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import delete, func, select

os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://onecart:onecart@localhost:5432/onecart_oms_test",
)
os.environ["ALLOW_TEST_PAYMENT_FIXTURES"] = "true"
os.environ["REQUIRE_ADMIN_MFA"] = "true"

from app.config import get_settings
from app.db import Base, get_engine, get_session_factory
from app.main import app
from app.models import (
    AccountStatus,
    AuthRateLimit,
    CourierOffer,
    CourierOfferStatus,
    DeliveryOtp,
    DispatchJob,
    DispatchJobStatus,
    Order,
    OrderStatus,
    ShopInventory,
    User,
    WalletEntry,
    utcnow,
)
from app.seed import ensure_seed_data
from app.services.dispatch import run_dispatch_cycle
from tests.auth_helpers import login_with_mfa


@pytest.fixture()
def qa_client():
    get_settings.cache_clear()
    engine = get_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with get_session_factory()() as db:
        ensure_seed_data(db)
        db.execute(delete(AuthRateLimit))
        for email in ("courier1@onecart.local", "courier2@onecart.local"):
            u = db.scalar(select(User).where(User.email == email))
            if u:
                u.account_status = AccountStatus.ACTIVE
                u.is_available = True
        db.commit()
    with TestClient(app) as client:
        yield client
    Base.metadata.drop_all(engine)


def _place_paid_order(client: TestClient, cust_hdr: dict[str, str], inv_id: int) -> int:
    res = client.post(
        "/api/v1/orders/checkout",
        headers={**cust_hdr, "Idempotency-Key": uuid.uuid4().hex},
        json={
            "pricing_mode": "PREPAID",
            "delivery_pin": "641002",
            "delivery_address": "128 DB Road, RS Puram, Coimbatore",
            "delivery_lat": 11.0168,
            "delivery_lng": 76.9558,
            "items": [{"inventory_id": inv_id, "quantity": 1}],
        },
    )
    assert res.status_code == 201, res.text
    oid = res.json()["id"]
    sig = client.post("/api/v1/payments/razorpay/test-fixture/sign", headers=cust_hdr, json={"order_id": oid}).json()
    body = {k: v for k, v in sig.items() if k != "amount_paise"}
    verify = client.post("/api/v1/payments/razorpay/verify", headers=cust_hdr, json=body)
    assert verify.status_code == 200 and verify.json()["status"] == "FINDING_COURIER"
    return oid


def test_dispatch_matrix_one_courier_two_couriers_none_decline_expiry_late_accept(qa_client: TestClient):
    c1 = {"Authorization": f"Bearer {login_with_mfa(qa_client, 'customer1@onecart.local')['access_token']}"}
    r1 = {"Authorization": f"Bearer {login_with_mfa(qa_client, 'courier1@onecart.local')['access_token']}"}
    r2 = {"Authorization": f"Bearer {login_with_mfa(qa_client, 'courier2@onecart.local')['access_token']}"}

    shops = qa_client.get("/api/v1/catalog/shops", headers=c1).json()
    inv_id = shops[0]["items"][0]["inventory_id"]

    # Case A: No courier available -> both orders stay QUEUED safely
    qa_client.post("/api/v1/courier/availability", headers=r1, json={"is_available": False})
    qa_client.post("/api/v1/courier/availability", headers=r2, json={"is_available": False})
    o1 = _place_paid_order(qa_client, c1, inv_id)
    o2 = _place_paid_order(qa_client, c1, inv_id)
    with get_session_factory()() as db:
        res = run_dispatch_cycle(db)
        assert res["offered"] == 0

    # Case B: 2 paid orders, 1 courier -> exactly 1 offered, 1 stays QUEUED
    qa_client.post("/api/v1/courier/availability", headers=r1, json={"is_available": True})
    with get_session_factory()() as db:
        res = run_dispatch_cycle(db)
        assert res["offered"] == 1
        # Worker restart simulation: running cycle again does NOT duplicate offers!
        res2 = run_dispatch_cycle(db)
        assert res2["offered"] == 0
    ws1 = qa_client.get("/api/v1/courier/workspace", headers=r1).json()
    assert ws1["pending_offer"] is not None
    first_offer_id = ws1["pending_offer"]["id"]

    # Case C: Decline requeues cleanly with decline cooldown before re-offer
    assert qa_client.post(f"/api/v1/courier/offers/{first_offer_id}/decline", headers=r1).status_code == 200
    with get_session_factory()() as db:
        declined_job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == ws1["pending_offer"]["order_id"]))
        assert declined_job is not None and declined_job.next_run_at > utcnow()
        # Advance past cooldown for deterministic test of 2-courier assignment
        declined_job.next_run_at = utcnow() - timedelta(seconds=1)
        db.commit()

    # Case D: 2 paid orders, 2 couriers -> each gets 1 distinct order
    qa_client.post("/api/v1/courier/availability", headers=r2, json={"is_available": True})
    with get_session_factory()() as db:
        res = run_dispatch_cycle(db)
        assert res["offered"] == 2
    ws1_b = qa_client.get("/api/v1/courier/workspace", headers=r1).json()
    ws2_b = qa_client.get("/api/v1/courier/workspace", headers=r2).json()
    assert ws1_b["pending_offer"]["order_id"] != ws2_b["pending_offer"]["order_id"]

    # Case E: Simultaneous acceptance on same offer -> one succeeds (200), duplicate loses (409) or idempotent without double row
    oid_a = ws1_b["pending_offer"]["order_id"]
    off_a = ws1_b["pending_offer"]["id"]
    def _try_accept(_):
        with TestClient(app) as tc:
            return tc.post(f"/api/v1/courier/offers/{off_a}/accept", headers=r1).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(_try_accept, [1, 2]))
    assert 200 in codes
    with get_session_factory()() as db:
        accepted_cnt = db.scalar(
            select(func.count()).select_from(CourierOffer).where(
                CourierOffer.order_id == oid_a,
                CourierOffer.status == CourierOfferStatus.ACCEPTED,
            )
        )
        assert accepted_cnt == 1

    # Case F: Expired offer rejects late acceptance!
    off_b = ws2_b["pending_offer"]["id"]
    with get_session_factory()() as db:
        offer = db.get(CourierOffer, off_b)
        offer.expires_at = utcnow() - timedelta(seconds=10)
        db.commit()
    late = qa_client.post(f"/api/v1/courier/offers/{off_b}/accept", headers=r2)
    assert late.status_code in {409, 410}


def test_tracking_otp_expiry_renewal_stale_gps_and_ai_timeout_fallback(qa_client: TestClient, monkeypatch):
    c1 = {"Authorization": f"Bearer {login_with_mfa(qa_client, 'customer1@onecart.local')['access_token']}"}
    r1 = {"Authorization": f"Bearer {login_with_mfa(qa_client, 'courier1@onecart.local')['access_token']}"}

    # AI provider timeout falls back cleanly to local deterministic search (no 500!)
    monkeypatch.setenv("AI_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("AI_API_KEY", "test-key")
    monkeypatch.setenv("AI_MODEL", "test-model")
    def _timeout(*args, **kwargs):
        raise httpx.ReadTimeout("Simulated AI timeout")
    monkeypatch.setattr(httpx, "post", _timeout)
    ai_res = qa_client.post("/api/v1/catalog/ai-search", headers=c1, json={"query": "2 idlis and 1 milk", "city": "Coimbatore"})
    assert ai_res.status_code == 200
    assert ai_res.json()["extraction_mode"] == "text_fallback"
    assert len(ai_res.json()["suggested_bundle"]) == 2

    # Price change before checkout triggers 409 reconfirmation
    shops = qa_client.get("/api/v1/catalog/shops", headers=c1).json()
    inv_id = shops[0]["items"][0]["inventory_id"]
    with get_session_factory()() as db:
        inv = db.get(ShopInventory, inv_id)
        old_price = inv.unit_price
        inv.unit_price = old_price + Decimal("15.00")
        db.commit()
    stale_checkout = qa_client.post(
        "/api/v1/orders/checkout",
        headers={**c1, "Idempotency-Key": uuid.uuid4().hex},
        json={
            "pricing_mode": "PREPAID",
            "delivery_pin": "641002",
            "delivery_address": "128 DB Road, RS Puram, Coimbatore",
            "delivery_lat": 11.0168,
            "delivery_lng": 76.9558,
            "items": [{"inventory_id": inv_id, "quantity": 1}],
            "expected_total": "96.50",
        },
    )
    assert stale_checkout.status_code == 409

    # Place order, dispatch, accept
    oid = _place_paid_order(qa_client, c1, inv_id)
    with get_session_factory()() as db:
        run_dispatch_cycle(db)
    ws = qa_client.get("/api/v1/courier/workspace", headers=r1).json()
    qa_client.post(f"/api/v1/courier/offers/{ws['pending_offer']['id']}/accept", headers=r1)
    ws = qa_client.get("/api/v1/courier/workspace", headers=r1).json()
    aid = ws["active_assignment_id"]
    pickup_id = ws["active_order"]["pickups"][0]["id"]

    # Delivery before pickup rejected
    assert qa_client.post(f"/api/v1/courier/orders/{oid}/deliver", headers=r1).status_code == 409

    # Valid GPS accepted, stale sequence rejected (409)
    now_dt = utcnow()
    assert qa_client.post(
        f"/api/v1/courier/orders/{oid}/location",
        headers=r1,
        json={"assignment_id": aid, "lat": 11.01, "lng": 76.95, "seq": 2, "recorded_at": now_dt.isoformat()},
    ).status_code == 200
    assert qa_client.post(
        f"/api/v1/courier/orders/{oid}/location",
        headers=r1,
        json={"assignment_id": aid, "lat": 11.02, "lng": 76.96, "seq": 1, "recorded_at": (now_dt - timedelta(seconds=30)).isoformat()},
    ).status_code == 409

    # Repeated pickup confirmation is idempotent (200)
    assert qa_client.post(f"/api/v1/courier/orders/{oid}/pickups/{pickup_id}/confirm", headers=r1).status_code == 200
    assert qa_client.post(f"/api/v1/courier/orders/{oid}/pickups/{pickup_id}/confirm", headers=r1).status_code == 200

    # Expire OTP -> rejected (400); refresh OTP -> works!
    with get_session_factory()() as db:
        otp_row = db.scalar(select(DeliveryOtp).where(DeliveryOtp.order_id == oid))
        otp_row.expires_at = utcnow() - timedelta(seconds=5)
        db.commit()
    old_otp = qa_client.get(f"/api/v1/orders/{oid}", headers=c1).json()["otp"]["customer_code"]
    assert qa_client.post(f"/api/v1/courier/orders/{oid}/otp/verify", headers=r1, json={"otp": old_otp or "123456"}).status_code == 400
    refreshed = qa_client.post(f"/api/v1/orders/{oid}/otp/refresh", headers=c1)
    assert refreshed.status_code == 200
    new_otp = refreshed.json()["otp"]["customer_code"]
    assert new_otp and len(new_otp) == 6
    assert qa_client.post(f"/api/v1/courier/orders/{oid}/otp/verify", headers=r1, json={"otp": new_otp}).status_code == 200

    # Repeated Mark Delivered produces EXACTLY ONE wallet earning entry, and tracking stops after DELIVERED!
    assert qa_client.post(f"/api/v1/courier/orders/{oid}/deliver", headers=r1).status_code == 200
    assert qa_client.post(f"/api/v1/courier/orders/{oid}/deliver", headers=r1).status_code == 200
    with get_session_factory()() as db:
        earnings = db.scalar(
            select(func.count()).select_from(WalletEntry).where(
                WalletEntry.order_id == oid,
                WalletEntry.kind == "DELIVERY_EARNING",
            )
        )
        assert earnings == 1
    assert qa_client.post(
        f"/api/v1/courier/orders/{oid}/location",
        headers=r1,
        json={"assignment_id": aid, "lat": 11.03, "lng": 76.97, "seq": 3, "recorded_at": utcnow().isoformat()},
    ).status_code == 409
