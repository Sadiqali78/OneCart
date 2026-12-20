"""End-to-end PostgreSQL integration tests covering all 12 OneCart OMS modules."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

# Point tests to the dedicated test database before importing app modules.
os.environ["DATABASE_URL"] = "postgresql+psycopg://onecart:onecart@localhost:5432/onecart_oms_test"
os.environ["ALLOW_TEST_PAYMENT_FIXTURES"] = "true"
os.environ["RAZORPAY_KEY_ID"] = ""
os.environ["RAZORPAY_KEY_SECRET"] = ""

from app.config import get_settings
from app.db import Base, get_engine, get_session_factory
from app.main import app
from app.models import CourierOffer, DeliveryOtp, DispatchJob, NotificationDeliveryLog, Order, OrderStatus
from app.security import razorpay_webhook_signature
from app.seed import ensure_seed_data
from app.services.dispatch import run_dispatch_cycle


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


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_full_two_shop_oms_lifecycle_and_modules(client: TestClient) -> None:
    cust_auth = _login(client, "customer1@onecart.local")
    courier_auth = _login(client, "courier1@onecart.local")
    admin_auth = _login(client, "admin@onecart.local")

    cust_h = _auth_header(cust_auth["access_token"])
    cour_h = _auth_header(courier_auth["access_token"])
    adm_h = _auth_header(admin_auth["access_token"])

    # 1. Auth profile & RBAC checks
    assert client.get("/api/v1/auth/me", headers=cust_h).json()["role"] == "customer"
    assert client.get("/api/v1/admin/overview", headers=cust_h).status_code == 403
    assert client.get("/api/v1/courier/workspace", headers=cust_h).status_code == 403
    assert client.get("/api/v1/catalog/shops", headers=cour_h).status_code == 403

    # 2. Catalog, Products & Persistent Cart + Pricing Engine
    shops = client.get("/api/v1/catalog/shops", headers=cust_h).json()
    assert len(shops) >= 2
    products = client.get("/api/v1/catalog/products", headers=cust_h).json()
    assert len(products) >= 2
    prod_detail = client.get(f"/api/v1/catalog/products/{products[0]['id']}", headers=cust_h).json()
    assert prod_detail["sku"] == products[0]["sku"]

    ai_res = client.post(
        "/api/v1/catalog/ai-search",
        headers=cust_h,
        json={"query": "1 milk, 2 bread, 1 coffee"},
    )
    assert ai_res.status_code == 200
    ai_data = ai_res.json()
    assert len(ai_data["connected_shops"]) == 2
    assert len(ai_data["suggested_bundle"]) >= 2

    inv_shop1 = shops[0]["items"][0]["inventory_id"]
    inv_shop2 = shops[1]["items"][0]["inventory_id"]

    # Single-shop cart can checkout
    cart_one = client.put(
        "/api/v1/cart/items",
        headers=cust_h,
        json={"inventory_id": inv_shop1, "quantity": 1},
    ).json()
    assert cart_one["shop_count"] == 1
    assert cart_one["can_checkout"] is True

    # Add second shop item -> Pricing Engine computes delivery + extra shop + platform fee + tax
    cart_two = client.put(
        "/api/v1/cart/items",
        headers=cust_h,
        json={"inventory_id": inv_shop2, "quantity": 2},
    ).json()
    assert cart_two["shop_count"] == 2
    assert cart_two["can_checkout"] is True
    assert Decimal(cart_two["pricing"]["delivery_fee"]) == Decimal("45.00")
    assert Decimal(cart_two["pricing"]["total_amount"]) > Decimal(cart_two["pricing"]["items_subtotal"])

    # Quote allows single shop and two shops
    bad_quote = client.post(
        "/api/v1/orders/quote",
        headers=cust_h,
        json={"items": [{"inventory_id": inv_shop1, "quantity": 1}, {"inventory_id": shops[0]["items"][1]["inventory_id"], "quantity": 1}]},
    )
    assert bad_quote.status_code == 200
    assert bad_quote.json()["shop_count"] == 1

    quote = client.post(
        "/api/v1/orders/quote",
        headers=cust_h,
        json={"items": [{"inventory_id": inv_shop1, "quantity": 1}, {"inventory_id": inv_shop2, "quantity": 2}]},
    ).json()
    assert quote["shop_count"] == 2
    assert quote["total_amount"] == cart_two["pricing"]["total_amount"]

    # 3. Idempotent Checkout
    idem_key = f"idem-{uuid.uuid4().hex}"
    checkout_payload = {
        "items": [
            {"inventory_id": inv_shop1, "quantity": 1},
            {"inventory_id": inv_shop2, "quantity": 2},
        ],
        "delivery_pin": "641002",
        "delivery_address": "128 DB Road, RS Puram, Coimbatore",
    }
    res1 = client.post(
        "/api/v1/orders/checkout",
        headers={**cust_h, "Idempotency-Key": idem_key},
        json=checkout_payload,
    )
    assert res1.status_code == 201, res1.text
    order = res1.json()
    order_id = order["id"]
    assert order["status"] == "PAYMENT_PENDING"
    assert len(order["pickups"]) == 2

    # Replay returns same order with 200
    res_replay = client.post(
        "/api/v1/orders/checkout",
        headers={**cust_h, "Idempotency-Key": idem_key},
        json=checkout_payload,
    )
    assert res_replay.status_code == 200
    assert res_replay.json()["id"] == order_id

    # Cart cleared after checkout
    assert client.get("/api/v1/cart", headers=cust_h).json()["items"] == []

    # 4. Payment verification (uncertain first, then verified)
    signed = client.post(
        "/api/v1/payments/razorpay/test-fixture/sign",
        headers=cust_h,
        json={"order_id": order_id},
    ).json()
    uncertain = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=cust_h,
        json={
            "order_id": order_id,
            "razorpay_order_id": signed["razorpay_order_id"],
            "razorpay_payment_id": signed["razorpay_payment_id"],
            "razorpay_signature": signed["razorpay_signature"],
            "simulated_outcome": "uncertain",
        },
    )
    assert uncertain.status_code == 200
    assert uncertain.json()["status"] == "PAYMENT_PENDING"

    verified = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=cust_h,
        json={
            "order_id": order_id,
            "razorpay_order_id": signed["razorpay_order_id"],
            "razorpay_payment_id": signed["razorpay_payment_id"],
            "razorpay_signature": signed["razorpay_signature"],
            "simulated_outcome": "captured",
        },
    )
    assert verified.status_code == 200
    assert verified.json()["status"] == "FINDING_COURIER"

    # 5. Dispatch & Courier Offer Decline -> Requeue -> Accept
    dispatch_res = client.post("/api/v1/admin/dispatch/run-once", headers=adm_h).json()
    assert dispatch_res["offered"] == 1

    ws1 = client.get("/api/v1/courier/workspace", headers=cour_h).json()
    offer1 = ws1["pending_offer"]
    assert offer1 is not None
    assert ws1["next_action"] == "RESPOND_TO_OFFER"

    # Decline offer -> requeued
    dec = client.post(f"/api/v1/courier/offers/{offer1['id']}/decline", headers=cour_h)
    assert dec.status_code == 200
    assert client.get(f"/api/v1/orders/{order_id}", headers=cust_h).json()["status"] == "FINDING_COURIER"

    # Force immediate next_run_at for deterministic re-offer in test
    db = get_session_factory()()
    try:
        job = db.query(DispatchJob).filter(DispatchJob.order_id == order_id).one()
        job.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()

    assert client.post("/api/v1/admin/dispatch/run-once", headers=adm_h).json()["offered"] == 1
    ws2 = client.get("/api/v1/courier/workspace", headers=cour_h).json()
    offer2 = ws2["pending_offer"]
    assert offer2 is not None

    accepted = client.post(f"/api/v1/courier/offers/{offer2['id']}/accept", headers=cour_h)
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "COURIER_ACCEPTED"

    ws_active = client.get("/api/v1/courier/workspace", headers=cour_h).json()
    assignment_id = ws_active["active_assignment_id"]
    assert assignment_id == offer2["id"]

    # 6. Live Tracking (accept valid monotonic update, reject stale seq)
    t0 = datetime.now(timezone.utc)
    loc1 = client.post(
        f"/api/v1/courier/orders/{order_id}/location",
        headers=cour_h,
        json={"assignment_id": assignment_id, "lat": 11.0168, "lng": 76.9558, "seq": 1, "recorded_at": t0.isoformat()},
    )
    assert loc1.status_code == 200
    assert loc1.json()["last_location_seq"] == 1

    stale_loc = client.post(
        f"/api/v1/courier/orders/{order_id}/location",
        headers=cour_h,
        json={"assignment_id": assignment_id, "lat": 11.0180, "lng": 76.9570, "seq": 1, "recorded_at": (t0 + timedelta(seconds=5)).isoformat()},
    )
    assert stale_loc.status_code == 409

    # 7. Pickup Checklists, Scan Receipt Document, & Shop Purchases
    p1 = order["pickups"][0]
    p2 = order["pickups"][1]

    # Toggle checklist item
    chk = client.post(
        f"/api/v1/courier/orders/{order_id}/pickups/{p1['id']}/items/{p1['items'][0]['id']}/check",
        headers=cour_h,
        json={"is_picked": True},
    )
    assert chk.status_code == 200
    assert chk.json()["pickups"][0]["items"][0]["is_picked"] is True

    # Scan shop receipt document
    scan_res = client.post(
        "/api/v1/documents/scan",
        headers=cour_h,
        data={"doc_type": "SHOP_RECEIPT", "order_id": str(order_id), "pickup_id": str(p1["id"])},
        files={"file": ("receipt1.txt", b"FreshMart Receipt RCPT-1042 Total: INR 70.00", "text/plain")},
    )
    assert scan_res.status_code == 201, scan_res.text
    doc_data = scan_res.json()
    assert doc_data["extracted_metadata"]["detected_amount"] == "70.00"
    assert doc_data["extracted_metadata"]["detected_receipt_no"] == "RCPT-1042"

    # Admin verifies scanned document
    ver_doc = client.post(f"/api/v1/admin/documents/{doc_data['id']}/verify", headers=adm_h)
    assert ver_doc.status_code == 200
    assert ver_doc.json()["verified_at"] is not None

    # Record shop 1 purchase (with variance)
    pur1 = client.post(
        f"/api/v1/courier/orders/{order_id}/pickups/{p1['id']}/purchase",
        headers=cour_h,
        json={
            "actual_amount": "70.00",
            "payment_method": "COMPANY_CARD",
            "receipt_number": "RCPT-1042",
            "document_id": doc_data["id"],
        },
    )
    assert pur1.status_code == 200
    assert Decimal(pur1.json()["pickups"][0]["purchase"]["actual_amount"]) == Decimal("70.00")

    # Confirm Pickup 1 -> stays COURIER_ACCEPTED, OTP not issued yet
    c1 = client.post(f"/api/v1/courier/orders/{order_id}/pickups/{p1['id']}/confirm", headers=cour_h)
    assert c1.status_code == 200
    assert c1.json()["status"] == "COURIER_ACCEPTED"
    assert c1.json()["otp"]["issued"] is False

    # Confirm Pickup 2 -> transitions to OUT_FOR_DELIVERY and generates OTP
    c2 = client.post(f"/api/v1/courier/orders/{order_id}/pickups/{p2['id']}/confirm", headers=cour_h)
    assert c2.status_code == 200
    assert c2.json()["status"] == "OUT_FOR_DELIVERY"
    assert c2.json()["otp"]["issued"] is True
    assert c2.json()["otp"]["customer_code"] is None  # Hidden from courier!

    # Customer sees decrypted OTP, Admin does not
    cust_order = client.get(f"/api/v1/orders/{order_id}", headers=cust_h).json()
    otp_code = cust_order["otp"]["customer_code"]
    assert otp_code is not None and len(otp_code) == 6
    adm_order = client.get(f"/api/v1/admin/orders/{order_id}", headers=adm_h).json()
    assert adm_order["otp"]["customer_code"] is None

    # 8. OTP Verification & Delivery Completion
    # Cannot mark delivered before OTP verification
    assert client.post(f"/api/v1/courier/orders/{order_id}/deliver", headers=cour_h).status_code == 400

    # Wrong OTP increments attempts
    bad_otp = client.post(
        f"/api/v1/courier/orders/{order_id}/otp/verify",
        headers=cour_h,
        json={"otp": "000000" if otp_code != "000000" else "999999"},
    )
    assert bad_otp.status_code == 400

    # Correct OTP succeeds
    ok_otp = client.post(
        f"/api/v1/courier/orders/{order_id}/otp/verify",
        headers=cour_h,
        json={"otp": otp_code},
    )
    assert ok_otp.status_code == 200
    assert ok_otp.json()["verified"] is True

    # Mark delivered -> consumes stock, releases courier, creates settlement
    delivered = client.post(f"/api/v1/courier/orders/{order_id}/deliver", headers=cour_h)
    assert delivered.status_code == 200
    assert delivered.json()["status"] == "DELIVERED"
    assert delivered.json()["settlement"] is not None

    # Courier is free again
    assert client.get("/api/v1/courier/workspace", headers=cour_h).json()["active_order"] is None

    # 9. Notifications (In-App, Push, SMS, WhatsApp) & Admin Reports / Settlements
    cust_notes = client.get("/api/v1/notifications", headers=cust_h).json()
    assert cust_notes["unread_count"] >= 1
    first_note_id = cust_notes["items"][0]["id"]
    assert client.post(f"/api/v1/notifications/{first_note_id}/read", headers=cust_h).json()["is_read"] is True

    logs = client.get("/api/v1/admin/notifications/logs", headers=adm_h).json()
    channels = {row["channel"] for row in logs}
    assert {"IN_APP", "PUSH", "SMS", "WHATSAPP"}.issubset(channels)

    settlements = client.get("/api/v1/admin/settlements", headers=adm_h).json()
    assert len(settlements) >= 1
    settled = client.post(f"/api/v1/admin/settlements/{order_id}/settle", headers=adm_h).json()
    assert settled["status"] == "SETTLED"

    reports = client.get("/api/v1/admin/reports", headers=adm_h).json()
    assert reports["delivered_orders"] >= 1
    assert Decimal(reports["gmv_inr"]) > Decimal("0.00")
    assert len(reports["courier_performance"]) >= 1


def test_webhook_idempotency_cancellation_and_refund(client: TestClient) -> None:
    cust_auth = _login(client, "customer2@onecart.local")
    adm_auth = _login(client, "admin@onecart.local")
    cust_h = _auth_header(cust_auth["access_token"])
    adm_h = _auth_header(adm_auth["access_token"])

    shops = client.get("/api/v1/catalog/shops", headers=cust_h).json()
    inv_a = shops[0]["items"][0]["inventory_id"]
    inv_b = shops[2]["items"][0]["inventory_id"]

    res = client.post(
        "/api/v1/orders/checkout",
        headers={**cust_h, "Idempotency-Key": f"cancel-{uuid.uuid4().hex}"},
        json={
            "items": [{"inventory_id": inv_a, "quantity": 1}, {"inventory_id": inv_b, "quantity": 1}],
            "delivery_pin": "641012",
            "delivery_address": "14 Cross Cut Road, Gandhipuram, Coimbatore",
        },
    )
    assert res.status_code == 201
    order = res.json()
    order_id = order["id"]
    provider_order_id = order["payment"]["provider_order_id"]
    amount_paise = order["payment"]["amount_paise"]

    # Webhook verification + deduplication
    webhook_payload = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": f"pay_wh_{uuid.uuid4().hex[:10]}",
                    "order_id": provider_order_id,
                    "amount": amount_paise,
                    "currency": "INR",
                    "status": "captured",
                }
            }
        },
    }
    raw_body = json.dumps(webhook_payload).encode("utf-8")
    sig = razorpay_webhook_signature(raw_body, get_settings().razorpay_webhook_secret)
    evt_id = f"evt_{uuid.uuid4().hex[:12]}"

    wh1 = client.post(
        "/api/v1/payments/razorpay/webhook",
        content=raw_body,
        headers={"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": evt_id, "Content-Type": "application/json"},
    )
    assert wh1.status_code == 200
    assert wh1.json()["status"] == "processed"

    wh_dup = client.post(
        "/api/v1/payments/razorpay/webhook",
        content=raw_body,
        headers={"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": evt_id, "Content-Type": "application/json"},
    )
    assert wh_dup.status_code == 200
    assert wh_dup.json()["status"] == "duplicate_ignored"

    # Customer cancels paid order -> REFUND_PENDING + Refund request created
    cancelled = client.post(
        f"/api/v1/orders/{order_id}/cancel",
        headers=cust_h,
        json={"reason": "Ordered wrong quantity"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "REFUND_PENDING"
    assert len(cancelled.json()["refunds"]) == 1

    # Admin processes full refund -> REFUNDED
    refunded = client.post(
        f"/api/v1/admin/orders/{order_id}/refund",
        headers=adm_h,
        json={"refund_type": "FULL", "reason": "Customer cancelled before dispatch", "approve": True},
    )
    assert refunded.status_code == 200
    assert refunded.json()["status"] == "REFUNDED"
    assert refunded.json()["refunds"][0]["status"] == "PROCESSED"
    assert len(client.get("/api/v1/admin/refunds", headers=adm_h).json()) >= 1


def test_admin_pricing_update(client: TestClient) -> None:
    adm_auth = _login(client, "admin@onecart.local")
    adm_h = _auth_header(adm_auth["access_token"])

    current = client.get("/api/v1/admin/pricing", headers=adm_h).json()
    updated = client.put(
        "/api/v1/admin/pricing",
        headers=adm_h,
        json={
            "base_delivery_fee": "35.00",
            "extra_shop_fee": "20.00",
            "platform_fee_percent": "6.00",
            "min_platform_fee": "12.00",
            "tax_percent": "5.00",
            "free_delivery_threshold": "1200.00",
        },
    )
    assert updated.status_code == 200
    assert Decimal(updated.json()["base_delivery_fee"]) == Decimal("35.00")

    # Restore default pricing
    client.put(
        "/api/v1/admin/pricing",
        headers=adm_h,
        json={
            "base_delivery_fee": current["base_delivery_fee"],
            "extra_shop_fee": current["extra_shop_fee"],
            "platform_fee_percent": current["platform_fee_percent"],
            "min_platform_fee": current["min_platform_fee"],
            "tax_percent": current["tax_percent"],
            "free_delivery_threshold": current["free_delivery_threshold"],
        },
    )


def test_three_locations_fifo_wallet_and_review(client: TestClient):
    customer = _auth_header(_login(client, "customer1@onecart.local")["access_token"])
    courier = _auth_header(_login(client, "courier1@onecart.local")["access_token"])
    admin = _auth_header(_login(client, "admin@onecart.local")["access_token"])
    client.post("/api/v1/courier/availability", headers=courier, json={"is_available": True})
    courier2 = _auth_header(_login(client, "courier2@onecart.local")["access_token"])
    client.post("/api/v1/courier/availability", headers=courier2, json={"is_available": False})
    result = client.post("/api/v1/catalog/ai-search", headers=customer, json={"query": "2 milk, 1 bread, 1 electrolytes, mysterious item"}).json()
    assert len(result["connected_shops"]) == 3, result
    assert result["clarifications"]
    assert all(i["product_name"] != "mysterious item" for i in result["suggested_bundle"])
    items = [{"inventory_id": i["inventory_id"], "quantity": i["quantity"]} for i in result["suggested_bundle"]]
    def paid_order(items):
        r = client.post("/api/v1/orders/checkout", headers={**customer, "Idempotency-Key": uuid.uuid4().hex}, json={"items": items, "delivery_pin": "641002", "delivery_address": "DB Road, RS Puram, Coimbatore"})
        assert r.status_code == 201, r.text
        order = r.json()
        signed = client.post("/api/v1/payments/razorpay/test-fixture/sign", headers=customer, json={"order_id": order["id"]}).json()
        payment = {"order_id": order["id"], "razorpay_order_id": signed["razorpay_order_id"], "razorpay_payment_id": signed["razorpay_payment_id"], "razorpay_signature": signed["razorpay_signature"]}
        for _ in range(2):
            r = client.post("/api/v1/payments/razorpay/verify", headers=customer, json=payment)
            assert r.status_code == 200, r.text
        return order
    first = paid_order(items)
    second = paid_order(items[:1])
    assert len(first["pickups"]) == 3 and len(second["pickups"]) == 1
    client.post("/api/v1/admin/dispatch/run-once", headers=admin)
    ws = client.get("/api/v1/courier/workspace", headers=courier).json()
    assert ws["pending_offer"]["order_id"] == first["id"]
    assert client.get(f"/api/v1/orders/{second['id']}", headers=customer).json()["status"] == "FINDING_COURIER"
    assert client.post(f"/api/v1/courier/offers/{ws['pending_offer']['id']}/accept", headers=courier).status_code == 200
    base = f"/api/v1/courier/orders/{first['id']}"
    assert client.post(base + "/deliver", headers=courier).status_code == 409
    pickup = first["pickups"][0]
    receipt = {"file": ("receipt.txt", b"INR 150.00", "text/plain")}
    args = {"doc_type":"SHOP_RECEIPT", "order_id": str(first["id"]), "pickup_id": str(pickup["id"])}
    scans = [client.post("/api/v1/documents/scan", headers=courier, data=args, files=receipt).json() for _ in range(2)]
    assert scans[0]["id"] == scans[1]["id"]
    purchase = {"actual_amount": "150.00", "payment_method": "COURIER_CASH", "document_id": scans[0]["id"]}
    for _ in range(2):
        r = client.post(base + f"/pickups/{pickup['id']}/purchase", headers=courier, json=purchase)
        assert r.status_code == 200, r.text
    for p in first["pickups"]:
        r = client.post(base + f"/pickups/{p['id']}/confirm", headers=courier)
        assert r.status_code == 200, r.text
        c = client.get(f"/api/v1/orders/{first['id']}", headers=customer).json()
        a = client.get(f"/api/v1/admin/orders/{first['id']}", headers=admin).json()
        assert c["status"] == a["status"]
        assert [p["status"] for p in c["pickups"]] == [p["status"] for p in a["pickups"]]
    otp = c["otp"]["customer_code"]
    wrong = "000000" if otp != "000000" else "111111"
    assert client.post(base + "/otp/verify", headers=courier, json={"otp":wrong}).status_code == 400
    assert client.post(base + "/deliver", headers=courier).status_code == 400
    assert client.post(base + "/otp/verify", headers=courier, json={"otp":otp}).status_code == 200
    for _ in range(2):
        assert client.post(base + "/deliver", headers=courier).status_code == 200
    entries = client.get("/api/v1/courier/wallet", headers=courier).json()["transactions"]
    assert sorted(e["kind"] for e in entries if e["order_id"] == first["id"]) == ["DELIVERY_EARNING", "PURCHASE_REIMBURSEMENT"]
    reimbursement = next(e for e in entries if e["order_id"] == first["id"] and e["kind"] == "PURCHASE_REIMBURSEMENT")
    assert reimbursement["status"] == "HELD"
    assert client.post(f"/api/v1/admin/wallet/{reimbursement['id']}/settle", headers=admin).status_code == 409
    assert client.post(f"/api/v1/admin/purchases/{reimbursement['purchase_id']}/approve", headers=admin).status_code == 200
    for _ in range(2):
        settled = client.post(f"/api/v1/admin/wallet/{reimbursement['id']}/settle", headers=admin)
        assert settled.json()["status"] == "SETTLED"
    adjustment = {"courier_id": reimbursement["courier_id"], "amount_paise": -100, "reason": "Test correction", "idempotency_key": uuid.uuid4().hex}
    first_adjustment = client.post("/api/v1/admin/wallet/adjustments", headers=admin, json=adjustment)
    repeated_adjustment = client.post("/api/v1/admin/wallet/adjustments", headers=admin, json=adjustment)
    assert first_adjustment.status_code == 200 and repeated_adjustment.json()["id"] == first_adjustment.json()["id"]

    client.post("/api/v1/admin/dispatch/run-once", headers=admin)
    assert client.get("/api/v1/courier/workspace", headers=courier).json()["pending_offer"]["order_id"] == second["id"]


def test_pdf_review_and_text_fallback(client: TestClient):
    import pymupdf
    customer = _auth_header(_login(client, "customer1@onecart.local")["access_token"])
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), "2 milk, 1 bread")
        data = document.tobytes()
    response = client.post("/api/v1/catalog/intake", headers=customer, files={"file": ("request.pdf", data, "application/pdf")})
    assert response.status_code == 200, response.text
    assert response.json()["text"] == "2 milk, 1 bread"
    corrected = client.post("/api/v1/catalog/ai-search", headers=customer, json={"query": "1 milk, 3 bread"}).json()
    assert sorted(i["quantity"] for i in corrected["suggested_bundle"]) == [1, 3]


def test_scanned_pdf_review(client: TestClient):
    import pymupdf
    if not (Path(__file__).resolve().parents[1] / "tessdata" / "eng.traineddata").exists() and not os.getenv("TESSDATA_PREFIX"):
        pytest.skip("OCR language data is not configured")
    with pymupdf.open() as source:
        page = source.new_page()
        page.insert_text((72, 90), "2 milk, 1 bread, 1 electrolytes", fontsize=24)
        image = page.get_pixmap(dpi=150).tobytes("png")
        with pymupdf.open() as scanned:
            scanned.new_page().insert_image(page.rect, stream=image)
            data = scanned.tobytes()
    customer = _auth_header(_login(client, "customer1@onecart.local")["access_token"])
    extracted = client.post("/api/v1/catalog/intake", headers=customer, files={"file": ("scan.pdf", data, "application/pdf")})
    assert extracted.status_code == 200, extracted.text
    assert extracted.json()["method"] == "pdf_ocr"
    assert extracted.json()["text"] == "2 milk, 1 bread, 1 electrolytes"


def test_voice_and_structured_model_contract(client: TestClient, monkeypatch):
    import httpx
    from app.services import ai_search, intake
    customer = _auth_header(_login(client, "customer1@onecart.local")["access_token"])
    monkeypatch.setenv("AI_API_KEY", "fixture-key")
    monkeypatch.setenv("AI_MODEL", "fixture-model")
    monkeypatch.setenv("TRANSCRIPTION_MODEL", "fixture-transcriber")
    def fake_provider(url, **kwargs):
        if url.endswith("audio/transcriptions"):
            assert kwargs["files"]["file"][0] == "request.wav"
            return httpx.Response(200, json={"text": "2 milk and something for dinner"}, request=httpx.Request("POST", url))
        assert kwargs["json"]["model"] == "fixture-model"
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"items": [{"name":"milk", "quantity": 2, "category":"dairy", "preferences": []}, {"name":"dinner", "quantity": None, "category":None, "preferences": []}], "clarifications": ["Specify dinner item"]})}}]}, request=httpx.Request("POST", url))
    monkeypatch.setattr(intake.httpx, "post", fake_provider)
    voice = client.post("/api/v1/catalog/intake", headers=customer, files={"file": ("request.wav", b"fixture audio bytes", "audio/wav")})
    assert voice.json()["text"] == "2 milk and something for dinner"
    assert voice.json()["requires_review"]
    reviewed = client.post("/api/v1/catalog/ai-search", headers=customer, json={"query": voice.json()["text"]}).json()
    assert reviewed["extraction_mode"] == "ai"
    assert len(reviewed["suggested_bundle"]) == 1
    assert reviewed["suggested_bundle"][0]["quantity"] == 2
    assert "Specify dinner item" in reviewed["clarifications"]
    def unavailable(*args, **kwargs):
        raise httpx.ConnectError("fixture provider unavailable")
    monkeypatch.setattr(ai_search.httpx, "post", unavailable)
    fallback = client.post("/api/v1/catalog/ai-search", headers=customer, json={"query":"1 bread"}).json()
    assert fallback["extraction_mode"] == "text_fallback"
    assert fallback["suggested_bundle"][0]["quantity"] == 1
