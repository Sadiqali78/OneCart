"""Tests for anti-starvation dispatch backoff, admin courier assignment, and availability toggles."""

from __future__ import annotations

from datetime import timedelta
import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

os.environ["DATABASE_URL"] = "postgresql+psycopg://onecart:onecart@localhost:5432/onecart_oms_test"
os.environ["ALLOW_TEST_PAYMENT_FIXTURES"] = "true"
os.environ["RAZORPAY_KEY_ID"] = ""
os.environ["RAZORPAY_KEY_SECRET"] = ""

from app.config import get_settings
from app.db import Base, get_engine, get_session_factory
from app.main import app
from app.models import (
    CourierOffer,
    CourierOfferStatus,
    DispatchJob,
    DispatchJobStatus,
    Order,
    OrderEvent,
    OrderStatus,
    User,
    UserRole,
    utcnow,
)
from app.seed import ensure_seed_data
from app.services.dispatch import expire_stale_offers, run_dispatch_cycle


@pytest.fixture(scope="module", autouse=True)
def reset_test_database():
    get_settings.cache_clear()
    engine = get_engine()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = get_session_factory()()
    try:
        ensure_seed_data(db)
    finally:
        db.close()
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _login(client: TestClient, email: str, password: str = "onecart-pass") -> dict:
    from tests.auth_helpers import login_with_mfa
    return login_with_mfa(client, email, password)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _reset_couriers_and_orders() -> tuple[int, int]:
    db = get_session_factory()()
    try:
        couriers = list(
            db.scalars(select(User).where(User.role == UserRole.COURIER).order_by(User.id.asc()))
        )
        for c in couriers:
            c.is_available = True
            c.last_assigned_at = None
        for offer in db.scalars(
            select(CourierOffer).where(
                CourierOffer.status.in_([CourierOfferStatus.PENDING, CourierOfferStatus.ACCEPTED])
            )
        ):
            offer.status = CourierOfferStatus.CANCELLED
        for job in db.scalars(
            select(DispatchJob).where(
                DispatchJob.status.in_([DispatchJobStatus.QUEUED, DispatchJobStatus.OFFERED])
            )
        ):
            job.status = DispatchJobStatus.CANCELLED
        db.commit()
        return couriers[0].id, couriers[1].id
    finally:
        db.close()


def _create_finding_courier_order(client: TestClient, cust_token: str) -> int:
    shops = client.get("/api/v1/catalog/shops", headers=_auth(cust_token)).json()
    inv_id = shops[0]["items"][0]["inventory_id"]
    resp = client.post(
        "/api/v1/orders/checkout",
        headers=_auth(cust_token),
        json={
            "pricing_mode": "AFTER_COLLECTION",
            "items": [{"inventory_id": inv_id, "quantity": 1}],
            "delivery_pin": "641002",
            "delivery_address": "128 DB Road, RS Puram, Coimbatore",
            "delivery_lat": 11.0168,
            "delivery_lng": 76.9558,
            "idempotency_key": f"disp-{uuid.uuid4().hex[:12]}",
        },
    )
    assert resp.status_code == 201, resp.text
    order = resp.json()
    assert order["status"] == OrderStatus.FINDING_COURIER
    return order["id"]


def test_expire_backoff_admin_action_needed_and_anti_starvation(client: TestClient) -> None:
    courier1_id, courier2_id = _reset_couriers_and_orders()
    cust = _login(client, "customer1@onecart.local")

    # Create an older order that has repeatedly expired (attempt_count=3) and a fresh order (attempt_count=0).
    old_order_id = _create_finding_courier_order(client, cust["access_token"])
    fresh_order_id = _create_finding_courier_order(client, cust["access_token"])

    now = utcnow()
    db = get_session_factory()()
    try:
        old_order = db.get(Order, old_order_id)
        fresh_order = db.get(Order, fresh_order_id)
        old_order.paid_at = now - timedelta(minutes=10)
        fresh_order.paid_at = now - timedelta(minutes=1)

        old_job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == old_order_id))
        fresh_job = db.scalar(select(DispatchJob).where(DispatchJob.order_id == fresh_order_id))
        old_job.attempt_count = 3
        old_job.status = DispatchJobStatus.OFFERED
        old_job.next_run_at = now - timedelta(seconds=5)
        old_order.status = OrderStatus.AWAITING_COURIER_ACCEPTANCE

        fresh_job.attempt_count = 0
        fresh_job.status = DispatchJobStatus.QUEUED
        fresh_job.next_run_at = now - timedelta(seconds=1)

        # Create expired offer on old order to verify cooldown backoff + ADMIN_ACTION_NEEDED.
        db.add(
            CourierOffer(
                order_id=old_order_id,
                courier_id=courier1_id,
                status=CourierOfferStatus.PENDING,
                offered_at=now - timedelta(minutes=2),
                expires_at=now - timedelta(seconds=5),
            )
        )
        # Keep only one courier free during dispatch cycle so priority order is deterministic.
        courier2 = db.get(User, courier2_id)
        courier2.is_available = False
        db.commit()

        expired = expire_stale_offers(db)
        assert expired == 1

        db.refresh(old_job)
        assert old_job.status == DispatchJobStatus.QUEUED
        remaining_cooldown = (old_job.next_run_at - now).total_seconds()
        assert 25 <= remaining_cooldown <= 35

        action_event = db.scalar(
            select(OrderEvent).where(
                OrderEvent.order_id == old_order_id,
                OrderEvent.event_type == "ADMIN_ACTION_NEEDED",
            )
        )
        assert action_event is not None

        # Even if old_job's cooldown has already elapsed, fresh_job (attempt_count=0) MUST be offered first!
        old_job.next_run_at = now - timedelta(seconds=2)
        db.commit()

        result = run_dispatch_cycle(db)
        assert result["offered"] == 1

        db.refresh(old_order)
        db.refresh(fresh_order)
        assert fresh_order.status == OrderStatus.AWAITING_COURIER_ACCEPTANCE
        assert old_order.status == OrderStatus.FINDING_COURIER
    finally:
        db.close()


def test_admin_assign_offer_auto_accept_reassign_conflicts_and_availability(client: TestClient) -> None:
    courier1_id, courier2_id = _reset_couriers_and_orders()
    cust = _login(client, "customer1@onecart.local")
    adm = _login(client, "admin@onecart.local")
    c1 = _login(client, "courier1@onecart.local")
    c2 = _login(client, "courier2@onecart.local")

    adm_h = _auth(adm["access_token"])
    cust_h = _auth(cust["access_token"])
    c1_h = _auth(c1["access_token"])
    c2_h = _auth(c2["access_token"])

    order1_id = _create_finding_courier_order(client, cust["access_token"])
    order2_id = _create_finding_courier_order(client, cust["access_token"])

    # RBAC check
    assert (
        client.post(
            f"/api/v1/admin/orders/{order1_id}/assign-courier",
            headers=cust_h,
            json={"courier_id": courier1_id},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/admin/couriers/{courier1_id}/availability",
            headers=cust_h,
            json={"is_available": False},
        ).status_code
        == 403
    )

    # Toggle courier2 offline -> assigning without force fails 409.
    toggle_off = client.post(
        f"/api/v1/admin/couriers/{courier2_id}/availability",
        headers=adm_h,
        json={"is_available": False},
    )
    assert toggle_off.status_code == 200
    assert toggle_off.json()["is_available"] is False
    assert toggle_off.json()["state"] == "OFFLINE"

    offline_resp = client.post(
        f"/api/v1/admin/orders/{order1_id}/assign-courier",
        headers=adm_h,
        json={"courier_id": courier2_id, "auto_accept": False},
    )
    assert offline_resp.status_code == 409
    assert "offline" in offline_resp.json()["detail"].lower()

    # Bring courier2 back online.
    toggle_on = client.post(
        f"/api/v1/admin/couriers/{courier2_id}/availability",
        headers=adm_h,
        json={"is_available": True},
    )
    assert toggle_on.status_code == 200
    assert toggle_on.json()["state"] == "AVAILABLE"

    # Manual offer assign (auto_accept=False) -> 120s pending offer visible in courier1 workspace.
    assign_offer = client.post(
        f"/api/v1/admin/orders/{order1_id}/assign-courier",
        headers=adm_h,
        json={"courier_id": courier1_id, "auto_accept": False},
    )
    assert assign_offer.status_code == 200, assign_offer.text
    order1_data = assign_offer.json()
    assert order1_data["status"] == OrderStatus.AWAITING_COURIER_ACCEPTANCE
    assert any(e["event_type"] == "ADMIN_ASSIGNED_COURIER" for e in order1_data["events"])

    ws1 = client.get("/api/v1/courier/workspace", headers=c1_h).json()
    assert ws1["pending_offer"] is not None
    assert ws1["pending_offer"]["order_id"] == order1_id

    # Assigning busy courier1 to order2 without force -> 409 Conflict naming order1.
    busy_resp = client.post(
        f"/api/v1/admin/orders/{order2_id}/assign-courier",
        headers=adm_h,
        json={"courier_id": courier1_id, "auto_accept": True},
    )
    assert busy_resp.status_code == 409
    assert f"#{order1_id}" in busy_resp.json()["detail"]

    # Reassigning order1 from courier1 -> courier2 cancels courier1's pending offer.
    reassign = client.post(
        f"/api/v1/admin/orders/{order1_id}/assign-courier",
        headers=adm_h,
        json={"courier_id": courier2_id, "auto_accept": True},
    )
    assert reassign.status_code == 200, reassign.text
    reassigned_data = reassign.json()
    assert reassigned_data["status"] == OrderStatus.COURIER_ACCEPTED
    assert reassigned_data["courier_name"] == c2["user"]["full_name"]

    ws1_after = client.get("/api/v1/courier/workspace", headers=c1_h).json()
    assert ws1_after["pending_offer"] is None
    ws2 = client.get("/api/v1/courier/workspace", headers=c2_h).json()
    assert ws2["active_order"] is not None
    assert ws2["active_order"]["id"] == order1_id

    # Force-reassigning courier2 from order1 (COURIER_ACCEPTED) to order2 releases order1 back to FINDING_COURIER.
    force_move = client.post(
        f"/api/v1/admin/orders/{order2_id}/assign-courier",
        headers=adm_h,
        json={"courier_id": courier2_id, "force": True, "auto_accept": True},
    )
    assert force_move.status_code == 200, force_move.text
    assert force_move.json()["status"] == OrderStatus.COURIER_ACCEPTED

    order1_after = client.get(f"/api/v1/admin/orders/{order1_id}", headers=adm_h).json()
    assert order1_after["status"] == OrderStatus.FINDING_COURIER
    assert any(e["event_type"] == "ADMIN_REASSIGNED_AWAY" for e in order1_after["events"])

    # Cannot force-reassign a courier who is already OUT_FOR_DELIVERY.
    db = get_session_factory()()
    try:
        o2 = db.get(Order, order2_id)
        o2.status = OrderStatus.OUT_FOR_DELIVERY
        db.commit()
    finally:
        db.close()

    transit_block = client.post(
        f"/api/v1/admin/orders/{order1_id}/assign-courier",
        headers=adm_h,
        json={"courier_id": courier2_id, "force": True, "auto_accept": True},
    )
    assert transit_block.status_code == 409
    assert "OUT_FOR_DELIVERY" in transit_block.json()["detail"]

    # Clean check on availability while courier is on delivery.
    avail_busy = client.post(
        f"/api/v1/admin/couriers/{courier2_id}/availability",
        headers=adm_h,
        json={"is_available": False},
    )
    assert avail_busy.status_code == 200
    assert avail_busy.json()["state"] == "ON_DELIVERY"
    assert avail_busy.json()["active_order_id"] == order2_id
