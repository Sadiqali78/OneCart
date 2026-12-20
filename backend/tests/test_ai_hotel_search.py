"""Tests for AI nearest customer-friendly hotel & restaurant search (English, Tamil, Tanglish)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

# Point tests to the dedicated test database before importing app modules.
os.environ["DATABASE_URL"] = "postgresql+psycopg://onecart:onecart@localhost:5432/onecart_oms_test"
os.environ["ALLOW_TEST_PAYMENT_FIXTURES"] = "true"
os.environ["RAZORPAY_KEY_ID"] = ""
os.environ["RAZORPAY_KEY_SECRET"] = ""

from app.config import get_settings
from app.db import Base, get_engine, get_session_factory
from app.main import app
from app.seed import ensure_seed_data
from app.services import ai_search, discovery

IST = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture(scope="module", autouse=True)
def setup_test_db():
    get_settings.cache_clear()
    engine = get_engine()
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with get_session_factory()() as db:
        ensure_seed_data(db)
        # Re-run seed to confirm idempotency does not duplicate hotels or menu SKUs.
        ensure_seed_data(db)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _customer_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "customer1@onecart.local", "password": "onecart-pass"},
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_nearest_distance_sorting_changes_with_coordinates(client: TestClient) -> None:
    headers = _customer_headers(client)

    # Near RS Puram, Coimbatore (Annapoorna Pure Veg Bhavan is at 11.0086, 76.9516)
    rsp_resp = client.post(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        json={
            "query": "nearest hotel",
            "city": "Coimbatore",
            "lat": 11.0086,
            "lng": 76.9516,
            "sort_by": "nearest",
            "include_external_places": False,
        },
    )
    assert rsp_resp.status_code == 200, rsp_resp.text
    rsp_data = rsp_resp.json()
    assert rsp_data["total_results"] >= 4
    rsp_dists = [r["distance_km"] for r in rsp_data["results"]]
    assert rsp_dists == sorted(rsp_dists)
    assert rsp_data["results"][0]["name"] == "Annapoorna Pure Veg Bhavan"
    assert rsp_data["results"][0]["area"] == "RS Puram"
    assert rsp_data["results"][0]["distance_km"] < 0.3
    assert rsp_data["results"][0]["estimated_eta_min"] >= 12

    # Near Peelamedu, Coimbatore (Nizam's Royal Courtyard is at 11.0283, 77.0273)
    peel_resp = client.get(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        params={
            "query": "nearest hotel",
            "city": "Coimbatore",
            "lat": 11.0283,
            "lng": 77.0273,
            "sort_by": "nearest",
            "include_external_places": False,
        },
    )
    assert peel_resp.status_code == 200, peel_resp.text
    peel_data = peel_resp.json()
    peel_dists = [r["distance_km"] for r in peel_data["results"]]
    assert peel_dists == sorted(peel_dists)
    assert peel_data["results"][0]["area"] == "Peelamedu"
    assert peel_data["results"][0]["name"] == "Nizam's Royal Courtyard"


@pytest.mark.parametrize(
    ("query", "expected_lang", "expected_diet", "expected_price", "expected_dish"),
    [
        ("nearest veg hotel", "en", "veg", "any", None),
        ("budget biryani near me", "en", "any", "budget", "biryani"),
        ("non veg family restaurant", "en", "non_veg", "any", None),
        ("idli dosa tiffin kadai", "tanglish", "any", "any", "idli"),
        ("pakathula kammi vila saivam saapadu hotel", "tanglish", "veg", "budget", "meals"),
        ("அருகில் சைவ தோசை ஹோட்டல்", "ta", "veg", "any", "dosa"),
        ("மலிவு பிரியாணி உணவகம்", "ta", "any", "budget", "biryani"),
        ("நல்ல குடும்பம் சாப்பாடு hotel", "mixed", "any", "any", "meals"),
        ("coffee near me", "en", "any", "any", "coffee"),
    ],
)
def test_multilingual_intent_parsing(
    query: str,
    expected_lang: str,
    expected_diet: str,
    expected_price: str,
    expected_dish: str | None,
) -> None:
    intent = ai_search.parse_hotel_intent_local(query)
    assert intent.detected_language == expected_lang, intent
    assert intent.dietary == expected_diet, intent
    assert intent.price_tier == expected_price, intent
    if expected_dish:
        assert expected_dish in intent.dish_keywords, intent
    assert intent.summary


def test_tamil_and_tanglish_live_search_results(client: TestClient) -> None:
    headers = _customer_headers(client)

    # Tamil pure veg dosa near Gandhipuram, Coimbatore
    ta_resp = client.post(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        json={
            "query": "அருகில் சைவ தோசை ஹோட்டல்",
            "lat": 11.0180,
            "lng": 76.9680,
            "include_external_places": False,
        },
    )
    assert ta_resp.status_code == 200, ta_resp.text
    ta_data = ta_resp.json()
    assert ta_data["parsed_intent"]["dietary"] == "veg"
    assert ta_data["parsed_intent"]["nearest_requested"] is True
    assert ta_data["results"], ta_data
    assert all(r["is_veg"] for r in ta_data["results"])
    assert any(any("dosa" in m["name"].lower() for m in r["menu_items"]) for r in ta_data["results"])
    assert ta_data["fallback_used"] is True
    assert ta_data["extraction_mode"] == "local_hybrid"

    # Tanglish budget saapadu near RS Puram, Coimbatore
    tl_resp = client.post(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        json={
            "query": "pakathula kammi vila saivam saapadu hotel",
            "lat": 11.0086,
            "lng": 76.9516,
            "include_external_places": False,
        },
    )
    assert tl_resp.status_code == 200, tl_resp.text
    tl_data = tl_resp.json()
    assert tl_data["results"]
    assert all(r["is_veg"] and r["price_tier"] == "budget" for r in tl_data["results"])
    assert tl_data["results"][0]["name"] == "Annapoorna Pure Veg Bhavan"
    assert tl_data["results"][0]["menu_items"]
    assert tl_data["results"][0]["orderable"] is True
    assert 0 <= tl_data["results"][0]["customer_friendly_score"] <= 100
    assert tl_data["results"][0]["highlights"]
    assert tl_data["results"][0]["match_reasons"]


def test_customer_friendly_filters_and_open_now(client: TestClient, monkeypatch) -> None:
    headers = _customer_headers(client)

    # Pure veg + budget + family-friendly + min_rating 4.6
    filt = client.post(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        json={
            "query": "",
            "veg_only": True,
            "budget_only": True,
            "family_friendly": True,
            "customer_friendly": True,
            "min_rating": 4.6,
            "lat": 11.0168,
            "lng": 76.9558,
            "include_external_places": False,
        },
    )
    assert filt.status_code == 200, filt.text
    rows = filt.json()["results"]
    assert rows
    assert all(
        r["is_veg"]
        and r["price_tier"] == "budget"
        and r["family_friendly"]
        and r["rating"] >= 4.6
        and r["customer_friendly_score"] >= 75
        for r in rows
    )

    # Open now deterministic check at 07:00 IST (Madurai Mess opens at 11:00 -> excluded!)
    with get_session_factory()() as db:
        early = ai_search.run_ai_hotel_search(
            db,
            query="biryani",
            open_now=True,
            include_external_places=False,
            reference_time=datetime(2026, 12, 19, 7, 0, tzinfo=IST),
        )
        assert early.total_results == 0
        assert early.clarifications

        lunch = ai_search.run_ai_hotel_search(
            db,
            query="budget biryani",
            open_now=True,
            include_external_places=False,
            reference_time=datetime(2026, 12, 19, 13, 0, tzinfo=IST),
        )
        assert lunch.total_results == 1
        assert lunch.results[0].name == "Madurai Mess & Biryani House"
        assert lunch.results[0].is_open is True

    # Explicit category filter is strict
    cafe_only = client.get(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        params={"category": "cafe", "include_external_places": False},
    )
    assert cafe_only.status_code == 200
    assert cafe_only.json()["results"]
    assert all(r["category"] == "cafe" for r in cafe_only.json()["results"])

    # Invalid partial coordinates rejected
    bad_coords = client.get(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        params={"query": "hotel", "lat": 12.97},
    )
    assert bad_coords.status_code == 400


def test_ai_provider_fallback_and_google_places_enrichment(client: TestClient, monkeypatch) -> None:
    headers = _customer_headers(client)

    # 1. Valid LLM response used when configured
    monkeypatch.setenv("AI_API_KEY", "fixture-ai-key")
    monkeypatch.setenv("AI_MODEL", "fixture-model")
    monkeypatch.delenv("PLACES_API_KEY", raising=False)

    def fake_ai_ok(url, **kwargs):
        payload = {
            "raw_query": "best ac veg hotel",
            "category": "hotel",
            "cuisines": ["South Indian"],
            "dietary": "veg",
            "price_tier": "any",
            "family_friendly": True,
            "customer_friendly": True,
            "hygienic": True,
            "ac_dining": True,
            "open_now": None,
            "min_rating": 4.5,
            "nearest_requested": False,
            "dish_keywords": [],
            "area_hint": None,
            "detected_language": "en",
            "summary": "AC Pure Veg Family Hotels rated 4.5+",
        }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(payload)}}]},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(ai_search.httpx, "post", fake_ai_ok)
    ok = client.post(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        json={"query": "best ac veg hotel", "lat": 11.0168, "lng": 76.9558},
    )
    assert ok.status_code == 200, ok.text
    ok_data = ok.json()
    assert ok_data["extraction_mode"] == "ai"
    assert ok_data["fallback_used"] is False
    assert ok_data["results"]
    assert all(r["is_veg"] and r["ac_dining"] and r["rating"] >= 4.5 for r in ok_data["results"])

    # 2. LLM outage gracefully falls back to local hybrid parser
    def fake_ai_down(*args, **kwargs):
        raise httpx.ConnectError("AI endpoint unreachable")

    monkeypatch.setattr(ai_search.httpx, "post", fake_ai_down)
    fb = client.post(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        json={"query": "budget biryani", "lat": 11.0002, "lng": 76.9718},
    )
    assert fb.status_code == 200, fb.text
    fb_data = fb.json()
    assert fb_data["extraction_mode"] == "ai_fallback"
    assert fb_data["fallback_used"] is True
    assert fb_data["results"]
    assert fb_data["results"][0]["name"] == "Madurai Mess & Biryani House"

    # 3. Google Places results merged as discovery-only (deduplicating catalog names)
    monkeypatch.delenv("AI_API_KEY", raising=False)
    monkeypatch.delenv("AI_MODEL", raising=False)
    monkeypatch.setenv("PLACES_API_KEY", "fixture-places-key")

    def fake_places(url, **kwargs):
        return httpx.Response(
            200,
            json={
                "places": [
                    {
                        "id": "gp-dup-1",
                        "displayName": {"text": "Annapoorna Pure Veg Bhavan"},
                        "formattedAddress": "DB Road, RS Puram, Coimbatore",
                        "primaryType": "restaurant",
                        "location": {"latitude": 11.0086, "longitude": 76.9516},
                        "rating": 4.7,
                        "userRatingCount": 900,
                        "priceLevel": "PRICE_LEVEL_INEXPENSIVE",
                        "currentOpeningHours": {"openNow": True},
                    },
                    {
                        "id": "gp-new-2",
                        "displayName": {"text": "Udupi Heritage Kitchen"},
                        "formattedAddress": "Cross Cut Road, Gandhipuram, Coimbatore",
                        "primaryType": "restaurant",
                        "location": {"latitude": 11.0185, "longitude": 76.9685},
                        "rating": 4.6,
                        "userRatingCount": 640,
                        "priceLevel": "PRICE_LEVEL_INEXPENSIVE",
                        "currentOpeningHours": {"openNow": True},
                        "editorialSummary": {"text": "Pure veg family dining"},
                    },
                ]
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(discovery.httpx, "post", fake_places)
    enriched = client.post(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        json={"query": "veg hotel", "lat": 11.0086, "lng": 76.9516},
    )
    assert enriched.status_code == 200, enriched.text
    en_data = enriched.json()
    assert en_data["places_provider_status"] == "available"
    names = [r["name"] for r in en_data["results"]]
    assert names.count("Annapoorna Pure Veg Bhavan") == 1
    ext = next(r for r in en_data["results"] if r["name"] == "Udupi Heritage Kitchen")
    assert ext["source"] == "places"
    assert ext["orderable"] is False
    assert ext["menu_items"] == []


def test_backwards_compatibility_with_existing_catalog_and_ai_search(client: TestClient) -> None:
    headers = _customer_headers(client)

    shops = client.get("/api/v1/catalog/shops", headers=headers).json()
    assert len(shops) >= 9
    assert shops[0]["name"] == "FreshMart Groceries"
    assert shops[1]["name"] == "GreenLeaf Bakery & Pantry"
    assert shops[2]["name"] == "DailyCare Pharmacy"

    # Existing multi-store bundle search remains completely unambiguous
    res1 = client.post(
        "/api/v1/catalog/ai-search",
        headers=headers,
        json={
            "query": "two milk, one bread, one electrolytes",
            "city": "Bengaluru",
            "delivery_pin": "560001",
            "lat": 12.9716,
            "lng": 77.5946,
        },
    ).json()
    assert not res1["clarifications"], res1
    assert len(res1["suggested_bundle"]) == 3
    assert len(res1["connected_shops"]) == 3

    res2 = client.post(
        "/api/v1/catalog/ai-search",
        headers=headers,
        json={"query": "1 milk, 2 bread, 1 coffee"},
    ).json()
    assert len(res2["connected_shops"]) == 2
    assert len(res2["suggested_bundle"]) == 3


def test_ai_search_synonyms_dietary_and_calm_clarifications(client: TestClient) -> None:
    headers = _customer_headers(client)

    # 1. "dosai" Tanglish synonym must match Ghee Roast Dosa / Rava Masala Dosa
    dosai = client.post(
        "/api/v1/catalog/ai-search",
        headers=headers,
        json={"query": "dosai"},
    ).json()
    assert dosai["matched_items"], dosai
    assert all("dosa" in m["product_name"].lower() for m in dosai["matched_items"]), dosai["matched_items"]
    assert len(dosai["clarifications"]) == 1

    # 2. "chicken biryani" must return ONLY Chicken Biryani (no Mutton, Veg, or Paneer!)
    cbir = client.post(
        "/api/v1/catalog/ai-search",
        headers=headers,
        json={"query": "chicken biryani"},
    ).json()
    names = [m["product_name"] for m in cbir["matched_items"]]
    assert names, cbir
    assert all("chicken" in n.lower() and "biryani" in n.lower() for n in names), names
    assert all("mutton" not in n.lower() and "paneer" not in n.lower() and "kuska" not in n.lower() for n in names), names
    assert len(cbir["clarifications"]) == 1
    assert not any("Confirm preferences" in c for c in cbir["clarifications"]), cbir["clarifications"]

    # 3. "nearest veg hotel" must NOT spam "Confirm preferences: hotel, nearest"
    nvh = client.post(
        "/api/v1/catalog/ai-search",
        headers=headers,
        json={"query": "nearest veg hotel"},
    ).json()
    assert nvh["matched_items"], nvh
    assert all("chicken" not in m["product_name"].lower() and "mutton" not in m["product_name"].lower() for m in nvh["matched_items"])
    assert not any("Confirm preferences" in c for c in nvh["clarifications"]), nvh["clarifications"]
    assert len(nvh["clarifications"]) == 1

    # 4. "biryani" must return a single concise clarification, not 6 noisy ones
    bir = client.post(
        "/api/v1/catalog/ai-search",
        headers=headers,
        json={"query": "biryani"},
    ).json()
    assert len(bir["matched_items"]) >= 3
    assert len(bir["clarifications"]) == 1, bir["clarifications"]

    # 5. "2 milk, 1 bread" sent to ai-hotels must NOT return random hotels
    grocery_hotel = client.post(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        json={"query": "2 milk, 1 bread", "city": "Coimbatore", "include_external_places": False},
    ).json()
    assert grocery_hotel["total_results"] == 0, grocery_hotel
    assert grocery_hotel["results"] == []
    assert grocery_hotel["clarifications"]
    assert "stores" in grocery_hotel["clarifications"][0].lower()

    # Default city browse without "nearest" should not spam coordinate prompt
    browse = client.post(
        "/api/v1/catalog/ai-hotels",
        headers=headers,
        json={"query": "veg hotel", "city": "Coimbatore", "include_external_places": False},
    ).json()
    assert browse["results"]
    assert not browse["clarifications"]
