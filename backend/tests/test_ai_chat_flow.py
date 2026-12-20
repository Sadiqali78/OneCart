"""End-to-end tests for unified AI chat, plural quantity parsing, alternatives, quote revalidation, and grounded Q&A."""

from __future__ import annotations

from decimal import Decimal
import os
import uuid

from fastapi.testclient import TestClient
import pytest

os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://onecart:onecart@localhost:5432/onecart_oms_test",
)
os.environ["ALLOW_TEST_PAYMENT_FIXTURES"] = "true"
os.environ["REQUIRE_ADMIN_MFA"] = "true"

from app.config import get_settings
from app.db import Base, get_engine, get_session_factory
from app.main import app
from app.seed import ensure_seed_data


@pytest.fixture()
def client():
    get_settings.cache_clear()
    engine = get_engine()
    Base.metadata.create_all(engine)
    with get_session_factory()() as db:
        ensure_seed_data(db)
    with TestClient(app) as c:
        yield c


def _login(client: TestClient, email: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "onecart-pass"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_ai_chat_plural_qty_alternatives_revalidation_and_grounded_qa(client: TestClient):
    c1 = _login(client, "customer1@onecart.local")
    c2 = _login(client, "customer2@onecart.local")

    # 1. Exact prompt parses plural "2 idlis" + "1 litre of milk" across 2 shops with 0 clarifications
    r = client.post(
        "/api/v1/catalog/ai-chat",
        headers=c1,
        json={
            "message": "Get 2 idlis and 1 litre of milk near me",
            "city": "Coimbatore",
            "delivery_pin": "641002",
            "lat": 11.0168,
            "lng": 76.9558,
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["intent"] == "shopping"
    sr = data["search_result"]
    assert sr["clarifications"] == []
    assert len(sr["connected_shops"]) == 2
    assert len(sr["grouped_by_shop"]) == 2
    by_name = {i["product_name"]: i["quantity"] for i in sr["suggested_bundle"]}
    assert by_name["Steamed Idli Plate"] == 2
    assert by_name["Organic Milk"] == 1

    # 2. Unavailable fruit suggests only produce alternative (Fresh Apples)
    r_alt = client.post(
        "/api/v1/catalog/ai-chat",
        headers=c1,
        json={
            "message": "Get 2 idlis and 1 litre of milk and 1 dragonfruit near me",
            "city": "Coimbatore",
            "delivery_pin": "641002",
            "lat": 11.0168,
            "lng": 76.9558,
        },
    )
    assert r_alt.status_code == 200
    d_alt = r_alt.json()
    assert d_alt["unavailable_items"]
    assert all(a["category"] in {"Produce", "Fruits"} for a in d_alt["alternatives"])

    # 3. Quote breakdown matches exact total; stale expected_total triggers 409
    items = [{"inventory_id": i["inventory_id"], "quantity": i["quantity"]} for i in sr["suggested_bundle"]]
    quote = client.post("/api/v1/orders/quote", headers=c1, json={"items": items}).json()
    expected = (
        Decimal(quote["items_subtotal"])
        + Decimal(quote["delivery_fee"])
        + Decimal(quote["platform_fee"])
        + Decimal(quote["tax_amount"])
        - Decimal(quote["discount_amount"])
    )
    assert Decimal(quote["total_amount"]) == expected == Decimal(sr["bundle_pricing"]["total_amount"])

    idem = uuid.uuid4().hex
    stale = client.post(
        "/api/v1/orders/checkout",
        headers={**c1, "Idempotency-Key": idem},
        json={
            "pricing_mode": "PREPAID",
            "delivery_pin": "641002",
            "delivery_address": "128 DB Road, RS Puram, Coimbatore",
            "delivery_lat": 11.0168,
            "delivery_lng": 76.9558,
            "items": items,
            "expected_total": "1.00",
        },
    )
    assert stale.status_code == 409

    # 4. Checkout + retry returns exact same order
    payload = {
        "pricing_mode": "PREPAID",
        "delivery_pin": "641002",
        "delivery_address": "128 DB Road, RS Puram, Coimbatore",
        "delivery_lat": 11.0168,
        "delivery_lng": 76.9558,
        "items": items,
        "expected_total": quote["total_amount"],
    }
    o1 = client.post("/api/v1/orders/checkout", headers={**c1, "Idempotency-Key": idem}, json=payload)
    o2 = client.post("/api/v1/orders/checkout", headers={**c1, "Idempotency-Key": idem}, json=payload)
    assert o1.status_code == 201 and o2.status_code == 200
    assert o1.json()["id"] == o2.json()["id"]
    oid = o1.json()["id"]

    # 5. Grounded quote & order Q&A + cross-order isolation
    q_fee = client.post("/api/v1/catalog/ai-chat", headers=c1, json={"message": "Why is delivery ₹45?"}).json()
    assert q_fee["intent"] == "quote_question"
    q_ord = client.post("/api/v1/catalog/ai-chat", headers=c1, json={"message": f"Has the courier picked up order #{oid}?"}).json()
    assert q_ord["intent"] == "order_question" and f"#{oid}" in q_ord["reply"]
    q_cross = client.post("/api/v1/catalog/ai-chat", headers=c2, json={"message": f"Where is order #{oid}?"}).json()
    assert q_cross["data_unavailable_reason"] == "ORDER_NOT_FOUND_OR_UNAUTHORIZED"
