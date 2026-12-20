"""Configurable delivery zones and catalog-backed or external place discovery."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import math
import os
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Shop, ShopInventory

DEFAULT_ZONES = {
    "Coimbatore": ["641001", "641002", "641004", "641011", "641012", "641014", "641018", "641035", "641045"],
    "Bengaluru": ["560001", "560034", "560038"],
}
DEFAULT_BOUNDS = {
    "Coimbatore": [10.90, 76.85, 11.15, 77.10],
    "Bengaluru": [12.80, 77.40, 13.15, 77.80],
}
DEFAULT_CITY = "Coimbatore"
DEFAULT_LAT = 11.0168
DEFAULT_LNG = 76.9558
IST = timezone(timedelta(hours=5, minutes=30))

HOSPITALITY_CATEGORIES = {"hotel", "restaurant", "cafe", "bakery", "fast_food", "diner", "food_court", "mess"}

# Rich curated profiles for seeded shops; unknown/custom shops automatically infer metadata.
SHOP_PROFILES: dict[str, dict[str, Any]] = {
    "Annapoorna Pure Veg Bhavan": {
        "area": "RS Puram",
        "cuisines": ["South Indian", "Tiffin"],
        "rating": 4.7,
        "review_count": 1240,
        "price_tier": "budget",
        "is_veg": True,
        "family_friendly": True,
        "hygienic": True,
        "ac_dining": True,
        "dine_in": True,
        "quick_pickup": True,
        "open_start": (6, 30),
        "open_end": (22, 30),
        "open_hours": "06:30–22:30",
        "highlights": ["Pure Veg", "Family-Friendly", "Hygienic Kitchen", "Budget-Friendly", "AC Dining", "Quick Pickup"],
    },
    "Saravana Family Tiffin & Hotel": {
        "area": "Saibaba Colony",
        "cuisines": ["South Indian", "Tiffin"],
        "rating": 4.5,
        "review_count": 890,
        "price_tier": "budget",
        "is_veg": True,
        "family_friendly": True,
        "hygienic": True,
        "ac_dining": False,
        "dine_in": True,
        "quick_pickup": True,
        "open_start": (7, 0),
        "open_end": (22, 0),
        "open_hours": "07:00–22:00",
        "highlights": ["Pure Veg", "Family-Friendly", "Hygienic Kitchen", "Budget-Friendly", "Quick Pickup"],
    },
    "Madurai Mess & Biryani House": {
        "area": "Race Course",
        "cuisines": ["Biryani", "Chettinad", "South Indian"],
        "rating": 4.4,
        "review_count": 1085,
        "price_tier": "budget",
        "is_veg": False,
        "family_friendly": False,
        "hygienic": True,
        "ac_dining": False,
        "dine_in": True,
        "quick_pickup": True,
        "open_start": (11, 0),
        "open_end": (23, 45),
        "open_hours": "11:00–23:45",
        "highlights": ["Budget-Friendly", "Hygienic Kitchen", "Quick Pickup", "Open Late"],
    },
    "Kaveri Grand Family Hotel": {
        "area": "Gandhipuram",
        "cuisines": ["South Indian", "North Indian"],
        "rating": 4.8,
        "review_count": 1620,
        "price_tier": "moderate",
        "is_veg": True,
        "family_friendly": True,
        "hygienic": True,
        "ac_dining": True,
        "dine_in": True,
        "quick_pickup": True,
        "open_start": (8, 0),
        "open_end": (23, 0),
        "open_hours": "08:00–23:00",
        "highlights": ["Pure Veg", "Family-Friendly", "Hygienic Kitchen", "AC Dining", "Dine-In"],
    },
    "Nizam's Royal Courtyard": {
        "area": "Peelamedu",
        "cuisines": ["Biryani", "North Indian", "Mughlai"],
        "rating": 4.6,
        "review_count": 940,
        "price_tier": "moderate",
        "is_veg": False,
        "family_friendly": True,
        "hygienic": True,
        "ac_dining": True,
        "dine_in": True,
        "quick_pickup": True,
        "open_start": (11, 30),
        "open_end": (23, 30),
        "open_hours": "11:30–23:30",
        "highlights": ["Family-Friendly", "Hygienic Kitchen", "AC Dining", "Dine-In", "Veg Options"],
    },
    "Dakshin Coastal Spice Cafe": {
        "area": "Race Course",
        "cuisines": ["Coastal", "South Indian", "Snacks"],
        "rating": 4.3,
        "review_count": 510,
        "price_tier": "moderate",
        "is_veg": False,
        "family_friendly": True,
        "hygienic": True,
        "ac_dining": True,
        "dine_in": True,
        "quick_pickup": True,
        "open_start": (7, 30),
        "open_end": (22, 30),
        "open_hours": "07:30–22:30",
        "highlights": ["AC Dining", "Hygienic Kitchen", "Quick Pickup", "Veg Options"],
    },
    "GreenLeaf Bakery & Pantry": {
        "area": "Saibaba Colony",
        "cuisines": ["Bakery", "Cafe", "Beverages"],
        "rating": 4.5,
        "review_count": 430,
        "price_tier": "moderate",
        "is_veg": True,
        "family_friendly": True,
        "hygienic": True,
        "ac_dining": False,
        "dine_in": False,
        "quick_pickup": True,
        "open_start": (7, 0),
        "open_end": (21, 30),
        "open_hours": "07:00–21:30",
        "highlights": ["Pure Veg", "Hygienic Kitchen", "Quick Pickup"],
    },
}


def price_symbol_for(tier: str) -> str:
    return {"budget": "₹", "moderate": "₹₹", "premium": "₹₹₹"}.get(tier, "₹₹")


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calculate great-circle distance in kilometers between two WGS84 coordinates."""
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return round(2 * radius * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1 - a))), 2)


def estimate_eta_min(distance_km: float | None) -> int | None:
    """Estimate pickup + delivery ETA minutes from distance."""
    if distance_km is None:
        return None
    return max(12, int(round(11 + distance_km * 4.0)))


def is_time_in_window(
    open_start: tuple[int, int],
    open_end: tuple[int, int],
    now: datetime | None = None,
) -> bool:
    """Check whether a local IST time falls within [open_start, open_end]. Handles overnight windows."""
    local_now = (now or datetime.now(IST)).astimezone(IST)
    current = local_now.hour * 60 + local_now.minute
    start_min = open_start[0] * 60 + open_start[1]
    end_min = open_end[0] * 60 + open_end[1]
    if start_min <= end_min:
        return start_min <= current <= end_min
    return current >= start_min or current <= end_min


def infer_area(address: str) -> str:
    addr = address.casefold()
    for label, hints in (
        ("RS Puram", ("rs puram", "r.s. puram", "db road", "d.b. road")),
        ("Saibaba Colony", ("saibaba colony", "nsr road", "n.s.r. road")),
        ("Gandhipuram", ("gandhipuram", "cross cut road", "crosscut")),
        ("Race Course", ("race course", "racecourse")),
        ("Peelamedu", ("peelamedu", "avinashi road", "hope college", "tidel park")),
        ("Saravanampatti", ("saravanampatti",)),
        ("Singanallur", ("singanallur",)),
        ("Town Hall", ("town hall",)),
        ("Ramanathapuram", ("ramanathapuram",)),
        ("Ukkadam", ("ukkadam", "ukkadami", "ukkadamm")),
        ("Brookefields", ("brookefields",)),
        ("MG Road", ("mg road", "residency road")),
        ("Indiranagar", ("indiranagar", "100ft", "12th main")),
        ("Koramangala", ("koramangala", "4th block", "5th block")),
    ):
        if any(h in addr for h in hints):
            return label
    parts = [p.strip() for p in address.split(",") if p.strip()]
    return parts[0] if parts else ""


def is_hospitality_shop(category: str, specialties: str | None = None) -> bool:
    norm = category.lower().strip().replace(" ", "_").replace("-", "_")
    if norm in HOSPITALITY_CATEGORIES:
        return True
    blob = (specialties or "").casefold()
    return any(w in blob for w in ("hotel", "restaurant", "tiffin", "biryani", "dosa", "idli", "saapadu", "meals", "dine-in"))


def build_shop_profile(
    shop: Shop,
    inventories: list[ShopInventory],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return rich hospitality metadata for a Shop, falling back to deterministic inference."""
    specialties_list = [s.strip() for s in (shop.specialties or "").split(",") if s.strip()]
    prices = [inv.unit_price for inv in inventories if inv.unit_price is not None]
    avg_price = (sum(prices, Decimal(0)) / Decimal(len(prices))).quantize(Decimal("0.01")) if prices else None

    if shop.name in SHOP_PROFILES:
        base = dict(SHOP_PROFILES[shop.name])
        is_open = is_time_in_window(base["open_start"], base["open_end"], now=now)
        return {
            **base,
            "avg_item_price": avg_price,
            "price_symbol": price_symbol_for(base["price_tier"]),
            "is_open": is_open,
            "specialties": specialties_list,
        }

    text = f"{shop.name} {shop.category} {shop.specialties or ''} {shop.address}".casefold()
    is_veg = ("pure veg" in text or "veg" in text) and "non-veg" not in text and "non veg" not in text and "biryani" not in text
    family_friendly = "family" in text or "bhavan" in text
    hygienic = "hygien" in text or "clean" in text or "pure veg" in text
    ac_dining = "ac dining" in text or "a/c" in text or " ac " in f" {text} "
    dine_in = "dine-in" in text or "dine in" in text or shop.category.lower() in {"hotel", "restaurant"}
    quick_pickup = "quick" in text or "pickup" in text or bool(inventories)

    if avg_price is None:
        price_tier = "budget" if ("budget" in text or "cheap" in text) else ("premium" if "premium" in text or "royal" in text else "moderate")
    elif avg_price <= Decimal("150.00"):
        price_tier = "budget"
    elif avg_price <= Decimal("320.00"):
        price_tier = "moderate"
    else:
        price_tier = "premium"

    cuisines: list[str] = []
    for label, kws in (
        ("South Indian", ("south indian", "tiffin", "dosa", "idli", "pongal", "saapadu")),
        ("North Indian", ("north indian", "naan", "paneer", "tandoor", "roti")),
        ("Biryani", ("biryani", "biriyani", "dum")),
        ("Coastal", ("coastal", "seafood", "fish")),
        ("Chettinad", ("chettinad", "madurai")),
        ("Bakery", ("bakery", "bread", "cake")),
        ("Cafe", ("cafe", "coffee", "kaapi", "tea")),
    ):
        if any(k in text for k in kws):
            cuisines.append(label)
    if not cuisines:
        cuisines = [shop.category.title()]

    highlights: list[str] = []
    if is_veg:
        highlights.append("Pure Veg")
    if family_friendly:
        highlights.append("Family-Friendly")
    if hygienic:
        highlights.append("Hygienic Kitchen")
    if price_tier == "budget":
        highlights.append("Budget-Friendly")
    if ac_dining:
        highlights.append("AC Dining")
    if quick_pickup:
        highlights.append("Quick Pickup")

    open_start, open_end = (7, 0), (22, 30)
    return {
        "area": infer_area(shop.address),
        "cuisines": cuisines,
        "rating": 4.2,
        "review_count": 120,
        "price_tier": price_tier,
        "price_symbol": price_symbol_for(price_tier),
        "avg_item_price": avg_price,
        "is_veg": is_veg,
        "family_friendly": family_friendly,
        "hygienic": hygienic,
        "ac_dining": ac_dining,
        "dine_in": dine_in,
        "quick_pickup": quick_pickup,
        "open_start": open_start,
        "open_end": open_end,
        "open_hours": "07:00–22:30",
        "is_open": is_time_in_window(open_start, open_end, now=now),
        "highlights": highlights,
        "specialties": specialties_list,
    }


def zones() -> dict[str, list[str]]:
    return json.loads(os.getenv("DELIVERY_ZONES_JSON", json.dumps(DEFAULT_ZONES)))


def orderable(category: str) -> bool:
    # Prescription drugs remain discovery-only until licensed pharmacy verification is enabled.
    # Fuel/errand partner catalog items (e.g. sealed can petrol pickup) are orderable in local Coimbatore mode.
    restricted = {"prescription", "prescription_drugs"}
    return category.lower().strip().replace(" ", "_").replace("-", "_") not in restricted


def ensure_orderable(inv: ShopInventory) -> None:
    if not orderable(inv.product.category) or not orderable(inv.shop.category):
        raise HTTPException(400, "This category is discovery-only and cannot be ordered")


def validate_destination(pin: str, lat: float, lng: float) -> str:
    if not any(pin.strip() in pins for pins in zones().values()):
        raise HTTPException(400, "This delivery PIN is outside configured service zones")
    bounds = json.loads(os.getenv("DELIVERY_BOUNDS_JSON", json.dumps(DEFAULT_BOUNDS)))
    city = next(city for city, pins in zones().items() if pin.strip() in pins)
    if city in bounds:
        south, west, north, east = bounds[city]
        if not (south <= lat <= north and west <= lng <= east):
            raise HTTPException(400, "Confirmed map pin is outside the service zone")
    return city


def fetch_google_places_hotels(
    *,
    city: str,
    query: str,
    lat: float | None,
    lng: float | None,
    page_size: int = 12,
) -> tuple[list[dict[str, Any]], str]:
    """Fetch external hotel/restaurant candidates from Google Places API (New) when configured."""
    key = os.getenv("PLACES_API_KEY", "").strip()
    if not key:
        return [], "unconfigured"
    try:
        text_query = f"{query.strip() or 'customer friendly hotels and restaurants'} in {city}"
        body: dict[str, Any] = {"textQuery": text_query, "pageSize": max(1, min(page_size, 20))}
        if lat is not None and lng is not None:
            body["locationBias"] = {
                "circle": {
                    "center": {"latitude": lat, "longitude": lng},
                    "radius": 6000.0,
                }
            }
        response = httpx.post(
            "https://places.googleapis.com/v1/places:searchText",
            json=body,
            headers={
                "X-Goog-Api-Key": key,
                "X-Goog-FieldMask": (
                    "places.id,places.displayName,places.formattedAddress,places.primaryType,"
                    "places.location,places.rating,places.userRatingCount,places.priceLevel,"
                    "places.currentOpeningHours.openNow,places.editorialSummary"
                ),
            },
            timeout=12,
        )
        response.raise_for_status()
        raw_places = response.json().get("places", [])
        mapped: list[dict[str, Any]] = []
        price_map = {
            "PRICE_LEVEL_FREE": "budget",
            "PRICE_LEVEL_INEXPENSIVE": "budget",
            "PRICE_LEVEL_MODERATE": "moderate",
            "PRICE_LEVEL_EXPENSIVE": "premium",
            "PRICE_LEVEL_VERY_EXPENSIVE": "premium",
        }
        for place in raw_places:
            location = place.get("location", {})
            price_tier = price_map.get(place.get("priceLevel", ""), "moderate")
            display = place.get("displayName", {}).get("text", "")
            summary = place.get("editorialSummary", {}).get("text", "") if isinstance(place.get("editorialSummary"), dict) else ""
            open_now = place.get("currentOpeningHours", {}).get("openNow")
            if not isinstance(open_now, bool):
                open_now = True
            primary_type = (place.get("primaryType") or "restaurant").replace("_", " ").lower()
            category = "hotel" if "hotel" in primary_type or "lodging" in primary_type else ("cafe" if "cafe" in primary_type or "coffee" in primary_type else ("bakery" if "bakery" in primary_type else "restaurant"))
            mapped.append(
                {
                    "id": place["id"],
                    "name": display,
                    "address": place.get("formattedAddress", ""),
                    "area": infer_area(place.get("formattedAddress", "")),
                    "category": category,
                    "lat": location.get("latitude"),
                    "lng": location.get("longitude"),
                    "rating": float(place.get("rating") or 4.0),
                    "review_count": int(place.get("userRatingCount") or 0),
                    "price_tier": price_tier,
                    "is_open": open_now,
                    "summary": summary,
                    "raw_type": primary_type,
                }
            )
        return mapped, "available"
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return [], "unavailable"


def discover_places(db: Session, city: str, query: str, lat: float | None, lng: float | None) -> dict:
    if city not in zones():
        raise HTTPException(400, "Select a supported city")
    terms = query.casefold().strip()
    shops = db.scalars(select(Shop).where(Shop.city == city)).all()
    items = [dict(id=f"catalog:{s.id}", shop_id=s.id, name=s.name, address=s.address,
                  category=s.category, lat=s.lat, lng=s.lng, specialties=s.specialties,
                  source="catalog", orderable=orderable(s.category) and bool(s.inventory_items))
             for s in shops if not terms or terms in f"{s.name} {s.category} {s.specialties}".casefold()]
    key = os.getenv("PLACES_API_KEY", "").strip()
    provider_status = "unconfigured"
    if key:
        try:
            body = {"textQuery": f"{query or 'restaurants grocery department stores pharmacies petrol stations'} in {city}", "pageSize": 20}
            if lat is not None and lng is not None:
                body["locationBias"] = {"circle": {"center": {"latitude": lat, "longitude": lng}, "radius": 5000.0}}
            response = httpx.post("https://places.googleapis.com/v1/places:searchText", json=body, headers={
                "X-Goog-Api-Key": key, "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,places.primaryType,places.location"}, timeout=12)
            response.raise_for_status()
            for place in response.json().get("places", []):
                location = place.get("location", {})
                items.append(dict(id=place["id"], shop_id=None, name=place.get("displayName", {}).get("text", ""),
                                  address=place.get("formattedAddress", ""), category=place.get("primaryType", "other"),
                                  lat=location.get("latitude"), lng=location.get("longitude"), specialties=None,
                                  source="Google Places", orderable=False))
            provider_status = "available"
        except (httpx.HTTPError, ValueError, KeyError):
            provider_status = "unavailable"
    if lat is not None and lng is not None:
        items.sort(key=lambda p: (p['lat']-lat)**2+(p['lng']-lng)**2 if p['lat'] is not None and p['lng'] is not None else float('inf'))
    return {"city": city, "provider_status": provider_status, "places": items}
