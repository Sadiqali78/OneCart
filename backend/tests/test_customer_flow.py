"""Customer identity boundaries and receipt-backed payment after collection."""
import os
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

os.environ["DATABASE_URL"] = "postgresql+psycopg://onecart:onecart@localhost:5432/onecart_oms_test"
os.environ["ALLOW_TEST_PAYMENT_FIXTURES"] = "true"
os.environ["RAZORPAY_KEY_ID"] = ""
os.environ["RAZORPAY_KEY_SECRET"] = ""

from app.config import get_settings
from app.db import Base, get_engine, get_session_factory
from app.main import app
from app.models import Payment, DispatchJob, DeliveryOtp, utcnow
from app.seed import ensure_seed_data


@pytest.fixture()
def client():
    get_settings.cache_clear()
    engine = get_engine()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with get_session_factory()() as db:
        ensure_seed_data(db)
    with TestClient(app) as client:
        yield client
    Base.metadata.drop_all(engine)


def login(client, email):
    from tests.auth_helpers import login_with_mfa
    data = login_with_mfa(client, email, "onecart-pass")
    return {"Authorization": f"Bearer {data['access_token']}"}


@pytest.mark.parametrize("query", ["two milk, one bread, one electrolytes", "10 milk, 10 bread, 10 electrolytes"])
def test_receipts_final_price_and_payment_before_handover(client, query, monkeypatch):
    monkeypatch.setenv("ALLOW_MVP_QUICK_PICKUP", "false")
    customer = login(client, "customer1@onecart.local")
    other_customer = login(client, "customer2@onecart.local")
    courier = login(client, "courier1@onecart.local")
    admin = login(client, "admin@onecart.local")
    basket = client.post("/api/v1/catalog/ai-search", headers=customer,
                         json={"query": query, "city": "Coimbatore",
                               "delivery_pin": "641002", "lat": 11.0168, "lng": 76.9558}).json()
    assert not basket["clarifications"], basket
    payload = {"pricing_mode": "AFTER_COLLECTION", "delivery_pin": "641002",
               "delivery_address": "DB Road, RS Puram, Coimbatore", "items": [
                   {"inventory_id": i["inventory_id"], "quantity": i["quantity"]} for i in basket["suggested_bundle"]]}
    headers = {**customer, "Idempotency-Key": uuid.uuid4().hex}
    result = client.post("/api/v1/orders/checkout", headers=headers, json=payload)
    assert result.status_code == 201, result.text
    order = result.json()
    assert len(order["pickups"]) == 3
    assert order["status"] == "FINDING_COURIER"
    assert order["payment"] is None and order["price_finalized_at"] is None
    order_id = order["id"]
    assert client.post("/api/v1/orders/checkout", headers=headers, json=payload).json()["id"] == order_id
    assert client.post("/api/v1/orders/checkout", headers=headers, json={**payload, "pricing_mode": "PREPAID"}).status_code == 409
    assert client.get(f"/api/v1/orders/{order_id}", headers=other_customer).status_code == 403
    assert client.post("/api/v1/admin/dispatch/run-once", headers=admin).status_code == 200
    ws = client.get("/api/v1/courier/workspace", headers=courier).json()
    assert client.post(f"/api/v1/courier/offers/{ws['pending_offer']['id']}/accept", headers=courier).status_code == 200
    base = f"/api/v1/courier/orders/{order_id}"
    actual_total = Decimal(0)
    for index, pickup in enumerate(order["pickups"]):
        path = f"{base}/pickups/{pickup['id']}"
        assert client.post(path + "/confirm", headers=courier).status_code == 409
        assert client.post(path + "/arrive", headers=customer).status_code == 403
        for _ in range(2):
            assert client.post(path + "/arrive", headers=courier).status_code == 200
        actual = Decimal(pickup["purchase"]["estimated_amount"]) + (Decimal("5") if index == 0 else Decimal("-2"))
        actual_total += actual
        purchase = {"actual_amount": str(actual), "payment_method": "COURIER_CASH"}
        assert client.post(path + "/purchase", headers=courier, json=purchase).status_code == 400
        doc = client.post("/api/v1/documents/scan", headers=courier,
                          data={"doc_type": "SHOP_RECEIPT", "order_id": str(order_id), "pickup_id": str(pickup["id"])},
                          files={"file": (f"receipt-{index}.txt", f"Receipt {index} INR {actual}".encode(), "text/plain")})
        assert doc.status_code == 201, doc.text
        purchase["document_id"] = doc.json()["id"]
        for _ in range(2):
            recorded = client.post(path + "/purchase", headers=courier, json=purchase)
            assert recorded.status_code == 200, recorded.text
        assert client.post(f"/api/v1/orders/{order_id}/cancel", headers=customer, json={"reason": "Changed mind"}).status_code == 409
        if index == 0:
            assert client.post(path + "/confirm", headers=courier).status_code == 409
            purchase_id = recorded.json()["pickups"][index]["purchase"]["id"]
            assert client.post(f"/api/v1/admin/purchases/{purchase_id}/approve", headers=admin).status_code == 200
        assert client.post(path + "/confirm", headers=courier).status_code == 409
        for item in pickup["items"]:
            assert client.post(path + f"/items/{item['id']}/check", headers=courier, json={"is_picked": True}).status_code == 200
        confirmed = client.post(path + "/confirm", headers=courier)
        assert confirmed.status_code == 200, confirmed.text
        assert client.post(path + "/confirm", headers=courier).status_code == 200
        if index < 2:
            assert confirmed.json()["payment"] is None
        assert client.post(path + f"/items/{pickup['items'][0]['id']}/check", headers=courier, json={"is_picked": False}).status_code == 409
    final = client.get(f"/api/v1/orders/{order_id}", headers=customer).json()
    expected = actual_total + sum(Decimal(final[k]) for k in ("delivery_fee", "platform_fee", "tax_amount"))
    assert Decimal(final["total_amount"]) == expected
    assert final["estimated_total"] == order["total_amount"]
    assert final["price_finalized_at"] and final["status"] == "OUT_FOR_DELIVERY"
    assert final["payment"]["amount_paise"] == int(expected * 100)
    assert final["otp"]["customer_code"] is None
    assert client.post(base + "/otp/verify", headers=courier, json={"otp": "123456"}).status_code == 409
    assert client.post(base + "/deliver", headers=courier).status_code == 409
    notes = client.get("/api/v1/notifications", headers=customer).json()["items"]
    assert sum(n["event_type"] == "SHOP_ARRIVED" for n in notes) == 3
    assert sum(n["event_type"] == "PRICE_FINALIZED" for n in notes) == 1
    signed = client.post("/api/v1/payments/razorpay/test-fixture/sign", headers=customer, json={"order_id": order_id}).json()
    body = {k: v for k, v in signed.items() if k != "amount_paise"}
    assert client.post("/api/v1/payments/razorpay/verify", headers=other_customer, json=body).status_code == 403
    for _ in range(2):
        paid = client.post("/api/v1/payments/razorpay/verify", headers=customer, json=body)
        assert paid.status_code == 200, paid.text
        assert paid.json()["status"] == "OUT_FOR_DELIVERY"
    otp = paid.json()["otp"]["customer_code"]
    assert otp
    assert client.post(f"/api/v1/orders/{order_id}/otp/refresh", headers=other_customer).status_code == 403
    assert client.post(f"/api/v1/orders/{order_id}/otp/refresh", headers=customer).json()["otp"]["customer_code"] == otp
    with get_session_factory()() as db:
        db.scalar(select(DeliveryOtp).where(DeliveryOtp.order_id == order_id)).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    renewed = client.post(f"/api/v1/orders/{order_id}/otp/refresh", headers=customer)
    assert renewed.status_code == 200
    otp = renewed.json()["otp"]["customer_code"]
    assert client.post(base + "/otp/verify", headers=courier, json={"otp": otp}).status_code == 200
    assert client.post(base + "/deliver", headers=courier).status_code == 200
    with get_session_factory()() as db:
        assert len(list(db.scalars(select(Payment).where(Payment.order_id == order_id)))) == 1
        assert len(list(db.scalars(select(DispatchJob).where(DispatchJob.order_id == order_id)))) == 1


@pytest.mark.parametrize("provider", ["google.com", "phone"])
def test_verified_identity_and_private_inbox(client, monkeypatch, provider):
    from app.routers import auth
    from app.services import identity
    claims = {"uid": f"fixture-{provider}", "firebase": {"sign_in_provider": provider}}
    if provider == "google.com":
        claims.update(email="new-customer@example.com", email_verified=True, name="New customer")
    else:
        claims["phone_number"] = "+919876543210"
    monkeypatch.setattr(auth, "verified_identity", lambda _: claims)
    monkeypatch.setattr(identity, "verified_identity", lambda _: claims)
    result = client.post("/api/v1/auth/firebase", json={"id_token": "fixture-id-token-not-a-real-token"})
    assert result.status_code == 200, result.text
    user = result.json()["user"]
    assert user["role"] == "customer"
    headers = {"Authorization": f"Bearer {result.json()['access_token']}"}
    assert client.get("/api/v1/auth/me", headers=headers).json()["id"] == user["id"]
    assert client.get("/api/v1/admin/overview", headers=headers).status_code == 403
    notes = client.get("/api/v1/notifications", headers=headers).json()["items"]
    assert notes[0]["event_type"] == "SIGNED_IN"
    other = login(client, "customer1@onecart.local")
    assert client.post(f"/api/v1/notifications/{notes[0]['id']}/read", headers=other).status_code == 403
    def expired(_):
        raise HTTPException(401, "Expired identity")
    monkeypatch.setattr(identity, "verified_identity", expired)
    assert client.get("/api/v1/orders", headers=headers).status_code == 401


def test_no_implicit_account_link_and_location_validation(client, monkeypatch):
    from app.routers import auth
    monkeypatch.setattr(auth, "verified_identity", lambda _: {
        "uid": "new-uid", "email": "admin@onecart.local", "email_verified": True})
    assert client.post("/api/v1/auth/firebase", json={"id_token": "fixture-id-token-not-a-real-token"}).status_code == 409
    customer = login(client, "customer1@onecart.local")
    bad = client.post("/api/v1/catalog/ai-search", headers=customer,
                      json={"query": "1 milk", "city": "Coimbatore", "delivery_pin": "641002", "lat": 0, "lng": 0})
    assert bad.status_code == 400
    result = client.post("/api/v1/catalog/ai-search", headers=customer, json={"query": "milk and unknown product"}).json()
    assert result["clarifications"] and not result["suggested_bundle"]


def test_login_attempt_limits_are_shared_and_persist_failures(client):
    for _ in range(10):
        result = client.post("/api/v1/auth/login", json={"email": "nobody@example.test", "password": "wrong-password"})
        assert result.status_code == 401
    limited = client.post("/api/v1/auth/login", json={"email": "NOBODY@example.test", "password": "wrong-password"})
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "300"
    assert login(client, "customer1@onecart.local")


def test_push_retries_and_removes_unregistered_devices(client, monkeypatch):
    import sys
    from types import SimpleNamespace
    from app.models import PushDevice, NotificationDeliveryLog
    from app.services import identity
    from app.services.notifications import create_notification, dispatch_push
    customer = login(client, "customer1@onecart.local")
    user_id = client.get("/api/v1/auth/me", headers=customer).json()["id"]
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "fixture-project")
    monkeypatch.delenv("PUSH_GATEWAY_URL", raising=False)
    monkeypatch.setattr(identity, "firebase_app", lambda: "fixture-app")
    class UnregisteredError(Exception):
        pass
    attempts = []
    def send(message, app):
        attempts.append(message)
        if len(attempts) == 1:
            raise RuntimeError("Temporary provider outage")
        return SimpleNamespace(responses=[SimpleNamespace(success=False, exception=UnregisteredError())])
    messaging = SimpleNamespace(UnregisteredError=UnregisteredError, send_each_for_multicast=send,
                                MulticastMessage=lambda **kw: kw, Notification=lambda **kw: kw,
                                AndroidConfig=lambda **kw: kw)
    monkeypatch.setitem(sys.modules, "firebase_admin", SimpleNamespace(messaging=messaging))
    with get_session_factory()() as db:
        db.add(PushDevice(user_id=user_id, token="fixture-registration-token"))
        note = create_notification(db, user_id=user_id, order_id=None, event_type="TEST",
                                   dedup_key="push-retry-test", title="Order update", body="Products collected", channels=("PUSH",))
        db.commit()
        dispatch_push(db)
        log = db.scalar(select(NotificationDeliveryLog).where(NotificationDeliveryLog.notification_id == note.id))
        assert log.status == "QUEUED"
        dispatch_push(db)
        assert log.status == "SENT"
        assert db.scalar(select(PushDevice).where(PushDevice.user_id == user_id)) is None
    assert len(attempts) == 2
