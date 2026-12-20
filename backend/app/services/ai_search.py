"""Structured request extraction and catalog-grounded suggestions."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from difflib import SequenceMatcher
import json
import os
import re
from typing import Any, Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Cart, CartItem, Order, Pickup, PickupStatus, Shop, ShopInventory, User
from app.schemas import (
    AiChatResponse,
    AiMatchedItemOut,
    AiSearchResponse,
    CartItemOut,
    HotelMenuItemOut,
    HotelSearchIntentOut,
    HotelSearchResponse,
    HotelSearchResultOut,
    RequestedItem,
)
from app.security import decrypt_otp_for_customer
from app.services.discovery import (
    build_shop_profile,
    estimate_eta_min,
    fetch_google_places_hotels,
    haversine_km,
    is_hospitality_shop,
    orderable,
    price_symbol_for,
    validate_destination,
    zones,
)
from app.services.pricing import compute_pricing_breakdown, get_active_pricing_config


class ExtractedRequest(BaseModel):
    items: list[RequestedItem] = Field(max_length=50)
    clarifications: list[str] = Field(default_factory=list, max_length=50)


_MULTILINGUAL_WORD_RE = re.compile(r"[\u0B80-\u0BFF]+|[a-zA-Z0-9]+")

# Canonical English catalog token mapping for English, Tanglish & Tamil queries in ai-search.
_CATALOG_SYNONYMS: dict[str, str] = {
    "dosai": "dosa",
    "thosai": "dosa",
    "dsoai": "dosa",
    "தோசை": "dosa",
    "idly": "idli",
    "idlie": "idli",
    "இட்லி": "idli",
    "biriyani": "biryani",
    "briyani": "biryani",
    "biriyni": "biryani",
    "பிரியாணி": "biryani",
    "பிரியானி": "biryani",
    "saapadu": "meal",
    "sapadu": "meal",
    "sapaadu": "meal",
    "sadam": "rice",
    "சாப்பாடு": "meal",
    "மீல்ஸ்": "meal",
    "தாலி": "thali",
    "kaapi": "coffee",
    "kapi": "coffee",
    "capi": "coffee",
    "காபி": "coffee",
    "காப்பி": "coffee",
    "paal": "milk",
    "பால்": "milk",
    "muttai": "egg",
    "முட்டை": "egg",
    "parota": "parotta",
    "porotta": "parotta",
    "barotta": "parotta",
    "பரோட்டா": "parotta",
    "sappathi": "chapathi",
    "chapati": "chapathi",
    "சப்பாத்தி": "chapathi",
    "uthapam": "uthappam",
    "uttapam": "uthappam",
    "ஊத்தப்பம்": "uthappam",
    "pongal": "pongal",
    "பொங்கல்": "pongal",
    "thayir": "curd",
    "தயிர்": "curd",
    "sambar": "sambar",
    "சாம்பார்": "sambar",
    "panner": "paneer",
    "பன்னீர்": "paneer",
    "koli": "chicken",
    "kozhi": "chicken",
    "சிக்கன்": "chicken",
    "கோழி": "chicken",
    "kari": "mutton",
    "மட்டன்": "mutton",
    "meen": "fish",
    "மீன்": "fish",
    "bajji": "bajji",
    "பஜ்ஜி": "bajji",
    "appam": "appam",
    "அப்பம்": "appam",
    "naan": "naan",
    "நான்": "naan",
    "roti": "roti",
    "ரொட்டி": "roti",
    "saivam": "veg",
    "saiva": "veg",
    "vegetarian": "veg",
    "சைவம்": "veg",
    "சைவ": "veg",
    "வெஜ்": "veg",
    "asaivam": "nonveg",
    "அசைவம்": "nonveg",
    "அசைவ": "nonveg",
    "tiffen": "tiffin",
    "breakfast": "tiffin",
    "டிபன்": "tiffin",
    "ஆப்பிள்": "apple",
    "thanni": "water",
    "tanni": "water",
    "paani": "water",
    "தண்ணீர்": "water",
    "தண்ணி": "water",
    "fuel": "petrol",
    "petrole": "petrol",
    "பெட்ரோல்": "petrol",
}

_SEARCH_FILLER_WORDS = {
    "please", "need", "want", "buy", "get", "me", "of", "a", "an", "the", "some",
    "would", "like", "can", "you", "deliver", "find", "show", "give", "suggest",
    "recommend", "for", "with", "and", "in", "on", "at", "to", "my", "is", "are",
    "nearest", "near", "nearby", "closest", "close", "around", "here",
    "hotel", "restaurant", "cafe", "bakery", "shop", "store", "kadai", "unavagam", "mess", "bhavan",
    "best", "top", "good", "customer", "friendly", "family", "budget", "cheap",
    "affordable", "open", "now", "hygienic", "clean", "ac", "pure",
    "pakathula", "pakkathula", "pakkathil", "arugil", "nalla", "kammi", "vila", "vilai",
    "venum", "irukka", "iruku", "kedaikum",
    "liter", "litre", "liters", "litres", "ltr", "ltrs", "kg", "kgs", "gram", "grams", "bottle", "bottles", "pack", "packs", "piece", "pieces", "pc", "pcs",
    "அருகில்", "பக்கத்துல", "பக்கத்தில்", "நல்ல", "மலிவு", "ஹோட்டல்", "உணவகம்", "கடை",
}

_PROTEIN_TERMS = {"chicken", "mutton", "fish"}
_NON_VEG_ITEM_TERMS = {"chicken", "mutton", "fish", "seafood", "egg", "prawn", "meat"}

_GROCERY_STAPLE_TERMS = {
    "milk", "paal", "bread", "egg", "eggs", "muttai", "apple", "apples",
    "water", "thanni", "petrol", "diesel", "fuel",
    "oil", "olive", "electrolyte", "electrolytes", "sanitizer", "hand sanitizer",
    "sugar", "salt", "atta", "flour", "soap", "shampoo", "toothpaste", "detergent",
    "vegetable", "vegetables", "fruit", "fruits", "grocery", "groceries",
    "pharmacy", "medicine", "medicines", "tablet", "tablets",
    "பால்", "முட்டை", "ஆப்பிள்", "தண்ணீர்", "பெட்ரோல்",
}


def tokens(text: str, *, apply_synonyms: bool = False) -> set[str]:
    result: set[str] = set()
    for word in _MULTILINGUAL_WORD_RE.findall(text.casefold()):
        if len(word) <= 1:
            continue
        if apply_synonyms and word in _CATALOG_SYNONYMS:
            result.add(_CATALOG_SYNONYMS[word])
        elif word.isascii():
            stem = word.rstrip("s")
            result.add(_CATALOG_SYNONYMS.get(stem, stem) if apply_synonyms else stem)
        else:
            result.add(word)
    return result


def _item_is_veg(inv: ShopInventory) -> bool:
    blob = f"{inv.product.name} {inv.product.description}".casefold()
    item_toks = tokens(blob)
    if item_toks & _NON_VEG_ITEM_TERMS:
        return False
    if "veg" in item_toks or "pure veg" in (inv.shop.specialties or "").casefold():
        return True
    return True


def _item_matches_dietary(inv: ShopInventory, *, req_veg: bool, req_nonveg: bool, req_proteins: set[str]) -> bool:
    item_toks = tokens(f"{inv.product.name} {inv.product.description}")
    name_toks = tokens(inv.product.name)
    if req_proteins:
        # Strict match: "chicken biryani" must NOT return mutton, veg, or paneer biryani!
        if not (req_proteins <= name_toks or req_proteins <= item_toks):
            return False
    if req_veg and not req_nonveg:
        if not _item_is_veg(inv):
            return False
    if req_nonveg and not req_veg:
        if not (item_toks & _NON_VEG_ITEM_TERMS):
            return False
    return True


def extract_local(query: str, inventories: list[ShopInventory]) -> ExtractedRequest:
    """Match catalog words with English/Tamil/Tanglish synonyms and strict dietary filters."""
    numbers = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
               "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}
    query = re.sub(r"\b(" + "|".join(numbers) + r")\b", lambda m: numbers[m.group().lower()], query, flags=re.I)
    # Normalize "non veg" / "non-veg" before tokenizing so dietary intent never splits into "veg"
    query_norm = re.sub(r"\bnon[\s-]+veg\b", "nonveg", query, flags=re.I)
    pieces = re.split(r"[,;\n]|\band\b", query_norm, flags=re.I)
    result = []
    clarifications = []
    for part in pieces:
        part = part.strip()
        if not part:
            continue
        words_raw = tokens(part, apply_synonyms=False)
        words = tokens(part, apply_synonyms=True)
        req_nonveg = "nonveg" in words
        req_veg = ("veg" in words) and not req_nonveg
        req_proteins = words & _PROTEIN_TERMS
        meaningful_raw = {w for w in (words_raw - _SEARCH_FILLER_WORDS) if not w.isdigit()}
        content_raw = meaningful_raw - {"veg", "nonveg"}
        meaningful = {w for w in (words - _SEARCH_FILLER_WORDS) if not w.isdigit()}
        content_words = meaningful - {"veg", "nonveg"}

        # First try exact raw product token matches (keeps "1 coffee" unambiguous from "Kumbakonam Degree Kaapi"),
        # then fall back to Tamil/Tanglish/English synonyms (so "dosai", "paal", "பிரியாணி" match accurately).
        raw_matching: list[ShopInventory] = []
        active_content = content_raw
        if content_raw:
            for inv in inventories:
                prod_words = tokens(inv.product.name)
                if not (prod_words & content_raw):
                    continue
                if not _item_matches_dietary(inv, req_veg=req_veg, req_nonveg=req_nonveg, req_proteins=req_proteins):
                    continue
                raw_matching.append(inv)
        if not raw_matching and content_words:
            active_content = content_words
            for inv in inventories:
                prod_words = tokens(inv.product.name)
                if not (prod_words & content_words):
                    continue
                if not _item_matches_dietary(inv, req_veg=req_veg, req_nonveg=req_nonveg, req_proteins=req_proteins):
                    continue
                raw_matching.append(inv)
        elif not content_raw and not content_words and (req_veg or req_nonveg):
            for inv in inventories:
                if _item_matches_dietary(inv, req_veg=req_veg, req_nonveg=req_nonveg, req_proteins=req_proteins):
                    if req_veg and "pure veg" not in (inv.shop.specialties or "").casefold():
                        continue
                    raw_matching.append(inv)

        # If some products match ALL requested content words (e.g. "chicken biryani"), drop partial-only matches.
        if active_content and raw_matching:
            full_matches = [inv for inv in raw_matching if active_content <= tokens(inv.product.name)]
            if full_matches:
                matching = full_matches
            else:
                best_overlap = max(len(tokens(inv.product.name) & active_content) for inv in raw_matching)
                matching = [inv for inv in raw_matching if len(tokens(inv.product.name) & active_content) == best_overlap]
        else:
            matching = raw_matching

        # Preserve deduplicated product names in stable order
        unique_names: list[str] = []
        seen_names: set[str] = set()
        for inv in matching:
            if inv.product.name not in seen_names:
                seen_names.add(inv.product.name)
                unique_names.append(inv.product.name)

        if not matching:
            result.append(RequestedItem(name=part[:160], quantity=None, category=None, preferences=[]))
            clarifications.append(f"Specify an available product for '{part}'.")
            continue

        if len(unique_names) == 1:
            inv = matching[0]
            name = inv.product.name
            name_words = tokens(name)
            synonym_words = words | name_words
            # Match plural/singular forms (e.g. "2 idlis", "2 apples", "1 litre of milk") cleanly.
            alt_terms = sorted({w for w in synonym_words if not w.isdigit() and len(w) >= 2}, key=len, reverse=True)
            quantity_match = re.search(
                r"\b(\d+)\s*(?:x\s*)?(?:(?:" + "|".join(re.escape(w) for w in alt_terms) + r")(?:s|es)?)\b",
                part,
                re.I,
            ) if alt_terms else None
            quantity = int(quantity_match.group(1)) if quantity_match else None
            if quantity is None:
                # Fallback to first standalone number in single-item phrase like "Get 2 idlis" or "1 litre of milk".
                nums = re.findall(r"\b(\d+)\b", part)
                if len(nums) == 1:
                    quantity = int(nums[0])
            if quantity is None:
                clarifications.append(f"Confirm quantity for {name}.")
            elif not 1 <= quantity <= 50:
                clarifications.append(f"Enter a quantity between 1 and 50 for {name}.")
                quantity = None
            extra = active_content - name_words
            if extra:
                clarifications.append(f"Confirm requested details for '{part}'; catalog match is {name}.")
                quantity = None
            result.append(
                RequestedItem(
                    name=name,
                    quantity=quantity,
                    category=inv.product.category,
                    preferences=sorted(extra) if extra else [],
                )
            )
        else:
            # Multiple options matched (e.g., "biryani", "dosai", or "nearest veg hotel") — stay concise!
            for inv in matching:
                if inv.product.name not in {r.name for r in result}:
                    result.append(
                        RequestedItem(
                            name=inv.product.name,
                            quantity=None,
                            category=inv.product.category,
                            preferences=[],
                        )
                    )
            clarifications.append(
                f"{len(unique_names)} options matched '{part}' — select your preferred item and confirm quantity."
            )

    if len(result) > 50 or len(pieces) > 50:
        clarifications.insert(0, "Please split this request into lists of at most 50 items.")
    return ExtractedRequest(items=result[:50], clarifications=list(dict.fromkeys(clarifications))[:50])


def extract_request(query: str, inventories: list[ShopInventory]) -> tuple[ExtractedRequest, str]:
    key = os.getenv("AI_API_KEY", "").strip()
    base = os.getenv("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("AI_MODEL", "").strip()
    if key and model:
        try:
            response = httpx.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"}, json={
                "model": model, "response_format": {"type": "json_object"}, "messages": [
                    {"role": "system", "content": "Extract the customer's requested products only. Return JSON {items:[{name:string,quantity:integer 1-50 or null,category:string or null,preferences:[string]}],clarifications:[string]}. Flag missing quantities, ambiguous products and preferences. Never invent products, prices or quantities."},
                    {"role": "user", "content": query}]}, timeout=25)
            response.raise_for_status()
            extracted = ExtractedRequest.model_validate_json(response.json()["choices"][0]["message"]["content"])
            return extracted, "ai"
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, ValidationError):
            return extract_local(query, inventories), "text_fallback"
    return extract_local(query, inventories), "text"


def run_ai_multi_store_search(db: Session, *, query: str, city: str | None = None,
                             delivery_pin: str | None = None, lat: float | None = None,
                             lng: float | None = None) -> AiSearchResponse:
    if any(v is not None for v in (delivery_pin, lat, lng)):
        if any(v is None for v in (delivery_pin, lat, lng)):
            raise HTTPException(400, "Provide the delivery PIN and both map coordinates")
        destination_city = validate_destination(delivery_pin, lat, lng)
        if city and city != destination_city:
            raise HTTPException(400, "Selected city does not match your delivery location")
        city = destination_city
    if city and city not in zones():
        raise HTTPException(400, "Choose a supported delivery city")
    stmt = select(ShopInventory).options(joinedload(ShopInventory.shop), joinedload(ShopInventory.product)).order_by(ShopInventory.id)
    if city:
        city_stmt = stmt.join(Shop).where(Shop.city == city)
        inventories = list(db.scalars(city_stmt))
        # Preserve backwards compatibility when a secondary zone (e.g. Bengaluru) has no dedicated catalog rows.
        if not inventories:
            inventories = list(db.scalars(stmt))
    else:
        inventories = list(db.scalars(stmt))
    extracted, mode = extract_request(query, inventories)
    clarifications = list(extracted.clarifications)
    if not extracted.items:
        clarifications.append("Enter the products and quantities you need, for example: 2 milk, 1 bread.")
    matched = {}
    bundle = {}
    for request in extracted.items:
        requested = tokens(request.name)
        candidates = []
        for inv in inventories:
            product_words = tokens(inv.product.name)
            if not requested or not requested <= product_words:
                continue
            available = inv.on_hand_qty - inv.reserved_qty
            if available <= 0 or not orderable(inv.product.category) or not orderable(inv.shop.category):
                continue
            score = len(requested & product_words)
            candidates.append((score, inv))
            matched[inv.id] = AiMatchedItemOut(inventory_id=inv.id, shop_id=inv.shop_id, shop_name=inv.shop.name,
                product_id=inv.product_id, sku=inv.product.sku, product_name=inv.product.name, unit=inv.product.unit,
                category=inv.product.category, unit_price=inv.unit_price, available_qty=available, relevance_score=score,
                match_reason="Catalog name match")
        candidates.sort(key=lambda row: (-row[0],
            (row[1].shop.lat - lat)**2 + (row[1].shop.lng - lng)**2 if lat is not None and lng is not None else 0,
            row[1].unit_price, row[1].id))
        if not candidates:
            msg = f"'{request.name}' is unavailable or restricted in the catalog."
            if not any(request.name in c for c in clarifications):
                clarifications.append(msg)
            continue
        best_score = candidates[0][0]
        best = [inv for score, inv in candidates if score == best_score]
        if len({inv.product_id for inv in best}) > 1:
            clarifications.append(f"Choose the exact product for '{request.name}'.")
            continue
        if request.preferences:
            preferences = tokens(" ".join(request.preferences))
            eligible = [i for i in best if preferences <= tokens(f"{i.product.name} {i.product.description} {i.product.unit}")]
            if not eligible:
                clarifications.append(f"Confirm preferences for {request.name}: {', '.join(request.preferences)}.")
                continue
            best = eligible
        if request.quantity is None:
            if not any(f"options matched" in c for c in extracted.clarifications):
                clarifications.append(f"Confirm quantity for {request.name}.")
            continue
        inv = next((i for i in best if i.on_hand_qty-i.reserved_qty >= request.quantity + bundle.get(i.id, 0) and request.quantity + bundle.get(i.id, 0) <= 50), None)
        if inv is None:
            clarifications.append(f"Insufficient availability for {request.quantity} x {request.name}.")
            continue
        bundle[inv.id] = bundle.get(inv.id, 0) + request.quantity
    items = []
    for inv in inventories:
        if inv.id in bundle:
            qty = bundle[inv.id]
            items.append(CartItemOut(inventory_id=inv.id, shop_id=inv.shop_id, shop_name=inv.shop.name, product_id=inv.product_id,
                sku=inv.product.sku, product_name=inv.product.name, unit=inv.product.unit, quantity=qty,
                unit_price=inv.unit_price, line_total=inv.unit_price*qty, available_qty=inv.on_hand_qty-inv.reserved_qty))
    shops = list(dict.fromkeys(item.shop_name for item in items))
    matched_shops = list(dict.fromkeys(m.shop_name for m in matched.values()))
    pricing = compute_pricing_breakdown(db, items_subtotal=sum((i.line_total for i in items), Decimal(0)), shop_count=len(shops))

    # Group suggested basket items by pickup shop for familiar checkout preview.
    grouped_map: dict[int, dict[str, Any]] = {}
    for item in items:
        entry = grouped_map.setdefault(
            item.shop_id,
            {"shop_id": item.shop_id, "shop_name": item.shop_name, "items": [], "subtotal": Decimal("0.00")},
        )
        entry["items"].append(item.model_dump(mode="json"))
        entry["subtotal"] += item.line_total
    grouped_by_shop = [
        {**g, "subtotal": str(g["subtotal"].quantize(Decimal("0.01")))} for g in grouped_map.values()
    ]

    # Suggest available in-stock alternatives when any requested item is unavailable.
    alternatives: list[AiMatchedItemOut] = []
    unavailable_requests = [r for r in extracted.items if r.category is None]
    if unavailable_requests:
        seen_alt: set[int] = set(matched.keys())
        fruit_hints = {"dragonfruit", "mango", "banana", "orange", "grape", "grapes", "berry", "fruit", "strawberry", "pineapple", "papaya", "guava"}
        for req_item in unavailable_requests:
            rtoks = tokens(req_item.name, apply_synonyms=True)
            scored_alts: list[tuple[float, ShopInventory]] = []
            for inv in inventories:
                avail = inv.on_hand_qty - inv.reserved_qty
                if inv.id in seen_alt or avail <= 0 or not orderable(inv.product.category) or not orderable(inv.shop.category):
                    continue
                score = 0.0
                if (rtoks & fruit_hints):
                    if inv.product.category.casefold() in {"produce", "fruits"}:
                        score += 5.0
                    else:
                        continue
                else:
                    sim = SequenceMatcher(None, req_item.name.casefold(), inv.product.name.casefold()).ratio()
                    score += sim * 2.0
                if score >= 0.7 or (rtoks & fruit_hints and score >= 5.0):
                    scored_alts.append((score, inv))
            scored_alts.sort(key=lambda row: (-row[0], row[1].unit_price, row[1].id))
            for score, inv in scored_alts[:3]:
                if inv.id in seen_alt:
                    continue
                seen_alt.add(inv.id)
                alternatives.append(
                    AiMatchedItemOut(
                        inventory_id=inv.id,
                        shop_id=inv.shop_id,
                        shop_name=inv.shop.name,
                        product_id=inv.product_id,
                        sku=inv.product.sku,
                        product_name=inv.product.name,
                        unit=inv.product.unit,
                        category=inv.product.category,
                        unit_price=inv.unit_price,
                        available_qty=inv.on_hand_qty - inv.reserved_qty,
                        relevance_score=max(1, int(round(score))),
                        match_reason=f"Available alternative for '{req_item.name}'",
                    )
                )

    # Deduplicate and keep clarifications concise (never repeat same unavailable phrase twice).
    clean_clarifications: list[str] = []
    seen_cl: set[str] = set()
    for c in clarifications:
        if c not in seen_cl:
            seen_cl.add(c)
            clean_clarifications.append(c)

    if items:
        summary = f"{len(items)} item(s) across {len(shops)} pickup location(s) · Est. total ₹{pricing.total_amount}."
    elif matched:
        summary = f"Found {len(matched)} matching item(s) across {len(matched_shops)} location(s). Confirm quantity to add."
    else:
        summary = "No matching items found. Try English, Tamil, or Tanglish names like '2 idlis and 1 litre of milk'."
    return AiSearchResponse(
        query=query,
        ai_summary=summary,
        connected_shops=shops,
        matched_items=list(matched.values()),
        suggested_bundle=items,
        bundle_pricing=pricing,
        requested_items=extracted.items,
        clarifications=clean_clarifications,
        alternatives=alternatives,
        grouped_by_shop=grouped_by_shop,
        extraction_mode=mode,
    )


_QUOTE_QUESTION_RE = re.compile(
    r"\b(why|how much|fee|delivery|platform|tax|total|quote|price|cost|bill|charge|breakdown|discount)\b",
    re.I,
)
_ORDER_QUESTION_RE = re.compile(
    r"\b(order|courier|rider|driver|pickup|picked|track|where|status|otp|code|deliver|delivered|arrive|eta|gps|location)\b",
    re.I,
)


def run_ai_chat(
    db: Session,
    *,
    customer: User,
    message: str,
    city: str | None = None,
    delivery_pin: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    order_id: int | None = None,
) -> AiChatResponse:
    """Grounded customer AI chat answering basket/quote/order questions from authorized DB data or building a shopping bundle."""
    text = message.strip()
    is_quote_q = bool(_QUOTE_QUESTION_RE.search(text)) and ("?" in text or re.search(r"\b(why|how|what|explain|show|breakdown)\b", text, re.I))
    is_order_q = bool(_ORDER_QUESTION_RE.search(text)) and (
        "?" in text
        or re.search(r"\b(has|is|where|what|when|status|my order|my otp|picked)\b", text, re.I)
    )

    if is_order_q:
        stmt = (
            select(Order)
            .where(Order.customer_id == customer.id)
            .options(
                joinedload(Order.courier),
                joinedload(Order.payment),
                joinedload(Order.delivery_otp),
                joinedload(Order.pickups).joinedload(Pickup.shop),
            )
            .order_by(Order.id.desc())
        )
        m_id = re.search(r"#?(\d+)\b", text)
        target_id = order_id or (int(m_id.group(1)) if m_id else None)
        order = None
        if target_id is not None:
            order = db.execute(stmt.where(Order.id == target_id)).unique().scalar_one_or_none()
            if order is None:
                return AiChatResponse(
                    intent="order_question",
                    reply=f"I could not find Order #{target_id} on your account.",
                    data_unavailable_reason="ORDER_NOT_FOUND_OR_UNAUTHORIZED",
                )
        else:
            order = db.execute(stmt.limit(1)).unique().scalar_one_or_none()
        if order is None:
            return AiChatResponse(
                intent="order_question",
                reply="You do not have any orders yet. Type a shopping request like 'Get 2 idlis and 1 litre of milk near me' to get started.",
                data_unavailable_reason="NO_ORDERS",
            )
        picked = [p for p in order.pickups if p.status == PickupStatus.PICKED_UP]
        total_stops = len(order.pickups)
        courier_name = order.courier.full_name if order.courier else None
        parts = [f"Order #{order.id} is currently {order.status.replace('_', ' ').title()} ({len(picked)} of {total_stops} pickup(s) completed)."]
        if courier_name:
            parts.append(f"Assigned courier: {courier_name}.")
        else:
            parts.append("No courier has been assigned yet.")
        if picked:
            parts.append("Picked up from: " + ", ".join(p.shop.name for p in picked) + ".")
        unavail: str | None = None
        if "otp" in text.casefold() or "code" in text.casefold():
            if order.delivery_otp and order.delivery_otp.code_encrypted and order.status == "OUT_FOR_DELIVERY":
                if order.pricing_mode == "AFTER_COLLECTION" and (order.payment is None or order.payment.status != "VERIFIED"):
                    parts.append("Your delivery OTP is locked until the final bill payment is verified.")
                    unavail = "OTP_LOCKED_PENDING_PAYMENT"
                else:
                    parts.append(f"Your 6-digit delivery OTP is {decrypt_otp_for_customer(order.id, order.delivery_otp.code_encrypted)}.")
            else:
                parts.append("Delivery OTP is not available yet (issued when all pickups are completed and payment is verified).")
                unavail = "OTP_UNAVAILABLE"
        if order.last_lat is not None and order.last_lng is not None and order.last_location_at is not None:
            parts.append(f"Last GPS update: ({order.last_lat:.5f}, {order.last_lng:.5f}) at {order.last_location_at.isoformat()}.")
        else:
            if any(w in text.casefold() for w in ("where", "gps", "location", "track")):
                parts.append("Live GPS position is unavailable — courier has not sent a location ping yet.")
                unavail = unavail or "GPS_UNAVAILABLE"
        parts.append(f"Total: ₹{order.total_amount} (Delivery: ₹{order.delivery_fee}, Platform fee: ₹{order.platform_fee}, Tax: ₹{order.tax_amount}).")
        return AiChatResponse(
            intent="order_question",
            reply=" ".join(parts),
            order_id=order.id,
            order_status=order.status,
            data_unavailable_reason=unavail,
        )

    if is_quote_q:
        cfg = get_active_pricing_config(db)
        cart = db.scalar(
            select(Cart)
            .where(Cart.customer_id == customer.id)
            .options(joinedload(Cart.items).joinedload(CartItem.inventory).joinedload(ShopInventory.shop))
        )
        if cart is None or not cart.items:
            # Also check the latest customer order if cart is empty!
            latest = db.scalar(
                select(Order)
                .where(Order.customer_id == customer.id)
                .options(joinedload(Order.pickups))
                .order_by(Order.id.desc())
                .limit(1)
            )
            if latest is not None:
                n_shops = max(1, len(latest.pickups))
                extra = max(0, n_shops - 1)
                return AiChatResponse(
                    intent="quote_question",
                    reply=(
                        f"Your cart is empty, so here is your latest Order #{latest.id} breakdown: "
                        f"Items ₹{latest.items_subtotal}, Delivery ₹{latest.delivery_fee} "
                        f"(base ₹{cfg.base_delivery_fee}"
                        + (f" + {extra} extra shop(s) × ₹{cfg.extra_shop_fee}" if extra else "")
                        + f"), Multi-store platform fee ₹{latest.platform_fee}"
                        + (" (₹0 for single-store orders)" if n_shops == 1 else f" (applies to {n_shops}-store orders)")
                        + f", Tax ₹{latest.tax_amount} ({cfg.tax_percent}% on fees) = Total ₹{latest.total_amount}."
                    ),
                    order_id=latest.id,
                    order_status=latest.status,
                )
            return AiChatResponse(
                intent="quote_question",
                reply=(
                    f"Your cart is currently empty. Delivery charges start at ₹{cfg.base_delivery_fee} for 1 shop, "
                    f"plus ₹{cfg.extra_shop_fee} for each additional pickup shop. "
                    f"Multi-store platform fee is ₹0 for 1 shop, or {cfg.platform_fee_percent}% (min ₹{cfg.min_platform_fee}) for 2+ shops, "
                    f"plus {cfg.tax_percent}% tax on fees."
                ),
                data_unavailable_reason="CART_EMPTY",
            )
        subtotal = sum((i.inventory.unit_price * i.quantity for i in cart.items), Decimal("0.00"))
        n_shops = len({i.inventory.shop_id for i in cart.items})
        pricing = compute_pricing_breakdown(db, items_subtotal=subtotal, shop_count=n_shops)
        extra = max(0, n_shops - 1)
        return AiChatResponse(
            intent="quote_question",
            reply=(
                f"Your current basket spans {n_shops} pickup location(s): "
                f"Items ₹{pricing.items_subtotal}, Delivery ₹{pricing.delivery_fee} "
                f"(base ₹{cfg.base_delivery_fee}"
                + (f" + {extra} extra shop(s) × ₹{cfg.extra_shop_fee}" if extra else "")
                + (f" - ₹{pricing.discount_amount} free-delivery discount" if pricing.discount_amount > 0 else "")
                + f"), Multi-store platform fee ₹{pricing.platform_fee}"
                + (" (₹0 for single-store orders)" if n_shops == 1 else f" ({cfg.platform_fee_percent}%, min ₹{cfg.min_platform_fee} for 2+ shops)")
                + f", Tax ₹{pricing.tax_amount} ({cfg.tax_percent}% on fees) = Estimated Total ₹{pricing.total_amount}."
            ),
        )

    # Default: shopping request -> run accurate multi-store AI search & quote!
    search_res = run_ai_multi_store_search(
        db,
        query=text,
        city=city,
        delivery_pin=delivery_pin,
        lat=lat,
        lng=lng,
    )
    unavailable = [r.name for r in search_res.requested_items if r.category is None]
    follow_up = search_res.clarifications[0] if search_res.clarifications else None
    reply = search_res.ai_summary
    if unavailable:
        reply += f" Unavailable: {', '.join(unavailable)}."
        if search_res.alternatives:
            reply += " Available alternatives: " + ", ".join(f"{a.product_name} ({a.shop_name}, ₹{a.unit_price})" for a in search_res.alternatives[:3]) + "."
    return AiChatResponse(
        intent="shopping",
        reply=reply,
        follow_up=follow_up,
        unavailable_items=unavailable,
        alternatives=search_res.alternatives,
        search_result=search_res,
    )


# ---------------------------------------------------------------------------
# AI Nearest Customer-Friendly Hotel & Restaurant Search (English/Tamil/Tanglish)
# ---------------------------------------------------------------------------

_TAMIL_RANGE_RE = re.compile(r"[\u0B80-\u0BFF]+")
_MULTILINGUAL_TOKEN_RE = re.compile(r"[\u0B80-\u0BFF]+|[a-zA-Z0-9]+")

_TANGLISH_MARKERS = {
    "pakathula", "pakkathula", "pakkathil", "arugil", "saapadu", "sapadu", "sapaadu",
    "kadai", "unavagam", "saivam", "asaivam", "kammi", "kami", "vilai", "vila",
    "malivu", "nalla", "kaalai", "thirandhu", "irukka", "iruku", "kedaikum", "venum",
    "parotta", "parota", "barotta", "dosai", "thosai", "biriyani", "briyani", "kaapi",
    "kari", "koli", "meen", "kuska", "uthapam", "sambar", "rasam", "salna",
}

_STOP_WORDS = {
    "a", "an", "the", "in", "on", "at", "for", "of", "to", "with", "and", "or", "is", "are",
    "me", "my", "near", "nearby", "nearest", "closest", "close", "around", "find", "show",
    "suggest", "recommend", "give", "want", "need", "looking", "please", "good", "best",
    "top", "very", "now", "open", "available", "here", "hotel", "hotels", "restaurant",
    "restaurants", "place", "places", "food", "eat", "shop", "store", "kadai", "unavagam",
    "venum", "irukka", "iruku", "kedaikum", "pakathula", "pakkathula", "pakkathil",
    "arugil", "nalla", "la", "le", "ku", "nu",
}

# Maps canonical dish keyword -> synonyms (English, Tanglish, Tamil Unicode)
_DISH_SYNONYMS: dict[str, tuple[str, ...]] = {
    "biryani": ("biryani", "biriyani", "briyani", "biriyni", "dum", "kuska", "பிரியாணி", "பிரியானி"),
    "idli": ("idli", "idly", "idlie", "இட்லி"),
    "dosa": ("dosa", "dosai", "thosai", "dsoai", "roast", "masala dosa", "ghee roast", "தோசை"),
    "uthappam": ("uthappam", "uthapam", "uttapam", "ஊத்தப்பம்"),
    "pongal": ("pongal", "ven pongal", "பொங்கல்"),
    "meals": ("meal", "meals", "saapadu", "sapadu", "sapaadu", "thali", "full meals", "lunch", "dinner", "சாப்பாடு", "மீல்ஸ்", "தாலி"),
    "tiffin": ("tiffin", "tiffen", "breakfast", "morning", "kaalai", "டிபன்", "காலை"),
    "parotta": ("parotta", "parota", "barotta", "bun parotta", "பரோட்டா"),
    "coffee": ("coffee", "kaapi", "kapi", "capi", "filter coffee", "decoction", "tea", "chai", "காபி", "காப்பி", "டீ"),
    "paneer": ("paneer", "panner", "butter masala", "பன்னீர்"),
    "naan": ("naan", "roti", "kulcha", "tandoori", "நான்", "ரொட்டி"),
    "chicken": ("chicken", "koli", "kozhi", "சிக்கன்", "கோழி"),
    "mutton": ("mutton", "lamb", "kari", "மட்டன்", "கறி"),
    "fish": ("fish", "seafood", "coastal", "meen", "மீன்"),
    "appam": ("appam", "stew", "அப்பம்"),
    "snacks": ("snack", "snacks", "bajji", "vada", "fritter", "evening", "பஜ்ஜி", "வடை", "சிற்றுண்டி"),
    "curd rice": ("curd rice", "thayir", "dahi rice", "தயிர் சாதம்"),
    "sambar rice": ("sambar", "sambar rice", "சாம்பார்"),
}

_CUISINE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "South Indian": ("south indian", "tiffin", "dosa", "dosai", "idli", "pongal", "saapadu", "sapadu", "meals", "sambar", "uthappam", "தமிழ்", "தோசை", "இட்லி", "சாப்பாடு", "டிபன்"),
    "North Indian": ("north indian", "naan", "roti", "kulcha", "paneer", "tandoor", "thali", "dal tadka", "பன்னீர்", "நான்", "ரொட்டி"),
    "Biryani": ("biryani", "biriyani", "briyani", "dum", "kuska", "hyderabadi", "பிரியாணி", "பிரியானி"),
    "Chettinad": ("chettinad", "madurai", "karaikudi", "parotta", "salna", "மதுரை", "செட்டிநாடு"),
    "Coastal": ("coastal", "seafood", "fish", "appam", "மீன்"),
    "Mughlai": ("mughlai", "kacchi", "handi", "royal"),
    "Bakery": ("bakery", "sourdough", "pastry", "cake", "bread"),
    "Cafe": ("cafe", "coffee", "kaapi", "tea", "chai", "காபி", "காப்பி"),
}

_NON_VEG_TERMS = (
    "non-veg", "non veg", "nonveg", "asaivam", "அசைவம்", "அசைவ",
    "chicken", "mutton", "fish", "seafood", "meat", "prawn", "egg", "kari", "koli", "kozhi", "meen",
    "சிக்கன்", "மட்டன்", "மீன்", "கோழி", "கறி",
)
_VEG_TERMS = (
    "pure veg", "pure-veg", "vegetarian", "veg", "saivam", "saiva", "sathvik", "veg only",
    "சுத்த சைவம்", "சைவம்", "சைவ", "வெஜ்",
)
_BUDGET_TERMS = (
    "budget", "cheap", "affordable", "low price", "low cost", "value", "pocket friendly",
    "economic", "inexpensive", "kammi", "kami", "vilai kammi", "vila kammi", "malivu",
    "மலிவு", "கம்மி", "பட்ஜெட்", "விலை கம்மி",
)
_PREMIUM_TERMS = ("premium", "luxury", "fine dine", "fine dining", "upscale", "royal", "grand", "உயர்")
_MODERATE_TERMS = ("moderate", "mid range", "mid-range", "medium price")
_FAMILY_TERMS = ("family", "family friendly", "family-friendly", "kids", "children", "parents", "குடும்பம்", "குடும்ப", "ஃபேமிலி")
_FRIENDLY_TERMS = (
    "customer friendly", "customer-friendly", "friendly", "good service", "polite",
    "welcoming", "trusted", "popular", "famous", "best", "top", "good", "nalla",
    "நல்ல", "சிறந்த", "பிரபல", "ஃபிரண்ட்லி",
)
_HYGIENE_TERMS = ("hygienic", "hygiene", "clean", "neat", "sanitized", "safe food", "சுத்தம்", "சுத்தமான", "ஹைஜீனிக்")
_AC_TERMS = ("ac dining", "a/c", "air conditioned", "air-conditioned", "ஏசி")
_OPEN_TERMS = ("open now", "currently open", "open", "available now", "late night", "thirandhu", "திறந்த", "திறந்து", "இப்போது")
_NEAREST_TERMS = (
    "nearest", "near me", "nearby", "closest", "close to me", "around me", "walking distance",
    "near", "pakathula", "pakkathula", "pakkathil", "pakkthula", "arugil",
    "அருகில்", "பக்கத்துல", "பக்கத்தில்",
)
_AREA_HINTS: dict[str, tuple[str, ...]] = {
    "RS Puram": ("rs puram", "r.s. puram", "db road", "d.b. road"),
    "Gandhipuram": ("gandhipuram", "cross cut road", "crosscut"),
    "Race Course": ("race course", "racecourse"),
    "Peelamedu": ("peelamedu", "avinashi road"),
    "Saibaba Colony": ("saibaba colony", "nsr road", "n.s.r. road"),
    "Saravanampatti": ("saravanampatti",),
    "Singanallur": ("singanallur",),
    "Town Hall": ("town hall",),
    "Ramanathapuram": ("ramanathapuram",),
    "Ukkadam": ("ukkadam", "ukkadami", "ukkadamm"),
    "Hope College": ("hope college",),
    "Brookefields": ("brookefields",),
    "Tidel Park": ("tidel park",),
    "MG Road": ("mg road", "mg rd", "residency road", "central"),
    "Indiranagar": ("indiranagar", "100ft", "100 ft", "12th main"),
    "Koramangala": ("koramangala", "4th block", "5th block"),
}

_PRICE_TIER_RANK = {"budget": 0, "moderate": 1, "premium": 2}


def _ml_tokens(text: str) -> list[str]:
    return [t.casefold() for t in _MULTILINGUAL_TOKEN_RE.findall(text)]


def _contains_any(
    text_cf: str,
    token_set: set[str],
    phrases: tuple[str, ...],
    *,
    allow_fuzzy: bool = True,
) -> bool:
    for phrase in phrases:
        p = phrase.casefold()
        if _TAMIL_RANGE_RE.search(p):
            if p in text_cf:
                return True
        elif " " in p or "-" in p:
            if p in text_cf:
                return True
        else:
            if p in token_set:
                return True
            if allow_fuzzy and len(p) >= 6:
                for tok in token_set:
                    if len(tok) >= 6 and SequenceMatcher(None, tok, p).ratio() >= 0.84:
                        return True
    return False


def _detect_language(query: str) -> Literal["en", "ta", "tanglish", "mixed"]:
    has_tamil = bool(_TAMIL_RANGE_RE.search(query))
    ascii_tokens = {t.casefold() for t in re.findall(r"[a-zA-Z]+", query)}
    has_tanglish = bool(ascii_tokens & _TANGLISH_MARKERS)
    if has_tamil and ascii_tokens:
        return "mixed"
    if has_tamil:
        return "ta"
    if has_tanglish:
        return "tanglish"
    return "en"


def _build_intent_summary(intent: HotelSearchIntentOut) -> str:
    parts: list[str] = []
    if intent.nearest_requested:
        parts.append("Nearest")
    if intent.dietary == "veg":
        parts.append("Pure Veg")
    elif intent.dietary == "non_veg":
        parts.append("Non-Veg")
    if intent.price_tier != "any":
        parts.append(intent.price_tier.title())
    if intent.family_friendly:
        parts.append("Family-Friendly")
    if intent.customer_friendly:
        parts.append("Customer-Friendly")
    if intent.hygienic:
        parts.append("Hygienic")
    if intent.ac_dining:
        parts.append("AC")
    if intent.category:
        parts.append(intent.category.title())
    elif not parts:
        parts.append("Hotels & Restaurants")
    if intent.open_now:
        parts.append("(Open Now)")
    headline = " ".join(parts)
    details = [headline]
    if intent.cuisines:
        details.append(", ".join(intent.cuisines))
    if intent.dish_keywords:
        details.append("Dish: " + ", ".join(intent.dish_keywords))
    if intent.area_hint:
        details.append("Area: " + intent.area_hint)
    if intent.min_rating:
        details.append(f"Rating ≥ {intent.min_rating:.1f}")
    return " • ".join(details)


def parse_hotel_intent_local(query: str) -> HotelSearchIntentOut:
    """Deterministic English, Tamil, and Tanglish intent parser with fuzzy matching."""
    raw = query.strip()
    cf = raw.casefold()
    toks = _ml_tokens(raw)
    tok_set = set(toks)

    # Category detection
    category: str | None = None
    if _contains_any(cf, tok_set, ("cafe", "coffee shop", "tea shop", "கபே")):
        category = "cafe"
    elif _contains_any(cf, tok_set, ("bakery", "bakehouse", "பேக்கரி")):
        category = "bakery"
    elif _contains_any(cf, tok_set, ("restaurant", "restaurants", "resturant", "restrant", "unavagam", "mess", "diner", "ரெஸ்டாரன்ட்", "உணவகம்", "மெஸ்")):
        category = "restaurant"
    elif _contains_any(cf, tok_set, ("hotel", "hotels", "bhavan", "tiffin", "kadai", "ஹோட்டல்", "பவன்", "கடை")):
        category = "hotel"

    # Dietary detection: check non-veg BEFORE veg and NEVER fuzzy-match antonyms (saivam vs asaivam)!
    dietary: Literal["any", "veg", "non_veg"] = "any"
    if _contains_any(cf, tok_set, _NON_VEG_TERMS, allow_fuzzy=False):
        dietary = "non_veg"
    elif _contains_any(cf, tok_set, _VEG_TERMS, allow_fuzzy=False):
        dietary = "veg"

    # Special standalone check for "ac" (avoid matching words containing "ac" inside them)
    ac_dining: bool | None = True if (_contains_any(cf, tok_set, _AC_TERMS) or "ac" in tok_set) else None

    # Price tier detection
    price_tier: Literal["any", "budget", "moderate", "premium"] = "any"
    if _contains_any(cf, tok_set, _BUDGET_TERMS):
        price_tier = "budget"
    elif _contains_any(cf, tok_set, _PREMIUM_TERMS):
        price_tier = "premium"
    elif _contains_any(cf, tok_set, _MODERATE_TERMS):
        price_tier = "moderate"

    family_friendly: bool | None = True if _contains_any(cf, tok_set, _FAMILY_TERMS) else None
    customer_friendly = _contains_any(cf, tok_set, _FRIENDLY_TERMS)
    hygienic: bool | None = True if _contains_any(cf, tok_set, _HYGIENE_TERMS) else None
    open_now: bool | None = True if _contains_any(cf, tok_set, _OPEN_TERMS) else None
    nearest_requested = _contains_any(cf, tok_set, _NEAREST_TERMS)

    # Min rating extraction e.g. "4.5+", "above 4.3", "4 star", "rating 4.5"
    min_rating: float | None = None
    rating_match = re.search(r"(?:rating\s*(?:of|above|over|>=?)?\s*|above\s+|over\s+)?([1-5](?:\.\d)?)\s*(?:\+|stars?|star|rating)?\b", cf)
    if rating_match:
        context_hit = any(k in cf for k in ("rating", "star", "+", "above", "over", "rated"))
        val = float(rating_match.group(1))
        if context_hit and 1.0 <= val <= 5.0:
            min_rating = val

    # Dish keywords (canonical)
    dish_keywords: list[str] = []
    for canonical, syns in _DISH_SYNONYMS.items():
        if _contains_any(cf, tok_set, syns):
            dish_keywords.append(canonical)

    # Cuisines
    cuisines: list[str] = []
    for label, kws in _CUISINE_KEYWORDS.items():
        if _contains_any(cf, tok_set, kws):
            cuisines.append(label)

    # Area hint
    area_hint: str | None = None
    for area, hints in _AREA_HINTS.items():
        if _contains_any(cf, tok_set, hints):
            area_hint = area
            break

    intent = HotelSearchIntentOut(
        raw_query=raw,
        category=category,
        cuisines=cuisines,
        dietary=dietary,
        price_tier=price_tier,
        family_friendly=family_friendly,
        customer_friendly=customer_friendly,
        hygienic=hygienic,
        ac_dining=ac_dining,
        open_now=open_now,
        min_rating=min_rating,
        nearest_requested=nearest_requested,
        dish_keywords=dish_keywords,
        area_hint=area_hint,
        detected_language=_detect_language(raw),
    )
    intent.summary = _build_intent_summary(intent)
    return intent


def extract_hotel_intent(query: str) -> tuple[HotelSearchIntentOut, str, bool]:
    """Use OpenAI-compatible AI when configured; always guard with deterministic local parser."""
    local_intent = parse_hotel_intent_local(query)
    if not query.strip():
        return local_intent, "local_hybrid", True

    key = os.getenv("AI_API_KEY", "").strip()
    base = os.getenv("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("AI_MODEL", "").strip()
    if not (key and model):
        return local_intent, "local_hybrid", True

    try:
        system_prompt = (
            "Parse the user's hotel/restaurant search query (may be English, Tamil, or Tanglish). "
            "Return ONLY valid JSON matching: "
            "{raw_query:str, category:'hotel'|'restaurant'|'cafe'|'bakery'|null, "
            "cuisines:[str], dietary:'any'|'veg'|'non_veg', "
            "price_tier:'any'|'budget'|'moderate'|'premium', "
            "family_friendly:bool|null, customer_friendly:bool, hygienic:bool|null, "
            "ac_dining:bool|null, open_now:bool|null, min_rating:float|null, "
            "nearest_requested:bool, dish_keywords:[str], area_hint:str|null, "
            "detected_language:'en'|'ta'|'tanglish'|'mixed', summary:str}."
        )
        response = httpx.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": model,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": query},
                ],
            },
            timeout=20,
        )
        response.raise_for_status()
        parsed = HotelSearchIntentOut.model_validate_json(
            response.json()["choices"][0]["message"]["content"]
        )
        parsed.raw_query = query.strip()
        if not parsed.summary:
            parsed.summary = _build_intent_summary(parsed)
        return parsed, "ai", False
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, ValidationError):
        return local_intent, "ai_fallback", True


def _compute_customer_friendly_score(
    *,
    rating: float,
    review_count: int,
    price_tier: str,
    family_friendly: bool,
    hygienic: bool,
    ac_dining: bool,
    dine_in: bool,
    quick_pickup: bool,
    is_open: bool,
    distance_km: float | None,
    is_catalog_orderable: bool,
    relevance_score: float,
) -> int:
    # Rating quality: up to 30 pts
    rating_pts = max(0.0, min(26.0, ((rating - 3.0) / 2.0) * 26.0))
    review_pts = min(4.0, (review_count / 1500.0) * 4.0)

    # Service & comfort traits: up to 25 pts
    trait_pts = 0.0
    if family_friendly:
        trait_pts += 8.0
    if hygienic:
        trait_pts += 9.0
    if ac_dining:
        trait_pts += 4.0
    if dine_in or quick_pickup:
        trait_pts += 4.0

    # Affordability: up to 15 pts
    price_pts = {"budget": 15.0, "moderate": 11.0, "premium": 7.0}.get(price_tier, 10.0)

    # Proximity: up to 18 pts (neutral 10 pts if coordinates unavailable)
    if distance_km is None:
        dist_pts = 10.0
    elif distance_km <= 0.5:
        dist_pts = 18.0
    elif distance_km <= 1.5:
        dist_pts = 16.0
    elif distance_km <= 3.0:
        dist_pts = 13.0
    elif distance_km <= 6.0:
        dist_pts = 9.0
    elif distance_km <= 10.0:
        dist_pts = 5.0
    else:
        dist_pts = 2.0

    open_pts = 7.0 if is_open else 0.0
    bonus_pts = (3.0 if is_catalog_orderable else 0.0) + min(2.0, relevance_score * 0.4)

    total = round(rating_pts + review_pts + trait_pts + price_pts + dist_pts + open_pts + bonus_pts)
    return max(0, min(100, int(total)))


def _dish_matches_text(canonical_dish: str, haystack_cf: str) -> bool:
    syns = _DISH_SYNONYMS.get(canonical_dish, (canonical_dish,))
    return any(s.casefold() in haystack_cf for s in syns)


def _infer_city_for_coords(city: str | None, delivery_pin: str | None, lat: float | None, lng: float | None) -> str:
    supported = zones()
    if delivery_pin is not None:
        if lat is None or lng is None:
            raise HTTPException(400, "Provide both map coordinates with delivery PIN")
        pin_city = validate_destination(delivery_pin, lat, lng)
        if city and city != pin_city:
            raise HTTPException(400, "Selected city does not match your delivery location")
        return pin_city
    if city:
        if city not in supported:
            raise HTTPException(400, "Choose a supported delivery city")
        return city
    return next(iter(supported.keys()), "Coimbatore")


def run_ai_hotel_search(
    db: Session,
    *,
    query: str = "",
    city: str | None = None,
    delivery_pin: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    veg_only: bool = False,
    budget_only: bool = False,
    price_tier: Literal["budget", "moderate", "premium"] | None = None,
    family_friendly: bool = False,
    customer_friendly: bool = False,
    open_now: bool = False,
    min_rating: float | None = None,
    max_distance_km: float | None = None,
    cuisine: str | None = None,
    category: Literal["hotel", "restaurant", "cafe", "bakery"] | None = None,
    sort_by: Literal["smart", "nearest", "rating", "customer_friendly", "budget"] = "smart",
    include_external_places: bool = True,
    limit: int = 15,
    reference_time: datetime | None = None,
) -> HotelSearchResponse:
    """Hybrid AI nearest customer-friendly hotel & restaurant search with English, Tamil & Tanglish support."""
    if (lat is None) != (lng is None):
        raise HTTPException(400, "Provide both lat and lng coordinates together")
    resolved_city = _infer_city_for_coords(city, delivery_pin, lat, lng)
    intent, extraction_mode, fallback_used = extract_hotel_intent(query)

    # Detect pure grocery/pharmacy shopping lists (e.g. "2 milk, 1 bread") sent to hotel search.
    # Ignore auto-inferred "Bakery" cuisine caused solely by the word "bread".
    raw_toks = tokens(query)
    has_grocery = bool(raw_toks & _GROCERY_STAPLE_TERMS)
    non_grocery_cuisines = [c for c in intent.cuisines if c != "Bakery"]
    has_hospitality_signal = bool(
        intent.category
        or non_grocery_cuisines
        or intent.dish_keywords
        or intent.dietary != "any"
        or intent.family_friendly
        or intent.customer_friendly
        or intent.hygienic
        or intent.ac_dining
        or intent.open_now
        or intent.min_rating is not None
        or intent.area_hint
    )
    if query.strip() and has_grocery and not has_hospitality_signal:
        return HotelSearchResponse(
            query=query,
            city=resolved_city,
            user_lat=lat,
            user_lng=lng,
            ai_summary="That looks like a grocery or pharmacy list rather than a hotel/restaurant search.",
            parsed_intent=intent,
            results=[],
            total_results=0,
            applied_filters={"sort_by": sort_by},
            clarifications=[
                "Use the Stores tab (or AI Multi-Store Search) to order grocery and pharmacy items like milk, bread, eggs, or essentials."
            ],
            extraction_mode=extraction_mode,
            fallback_used=fallback_used,
            places_provider_status="skipped",
        )

    # Combine explicit API filters with parsed natural-language intent filters.
    eff_veg = veg_only or intent.dietary == "veg"
    eff_non_veg = (not veg_only) and intent.dietary == "non_veg"
    eff_price_tier: str | None = price_tier or ("budget" if budget_only else (intent.price_tier if intent.price_tier != "any" else None))
    eff_family = family_friendly or bool(intent.family_friendly)
    eff_customer_friendly = customer_friendly or intent.customer_friendly
    eff_hygienic = bool(intent.hygienic)
    eff_ac = bool(intent.ac_dining)
    eff_open_now = open_now or bool(intent.open_now)
    eff_min_rating = min_rating if min_rating is not None else intent.min_rating
    eff_category = category or intent.category
    eff_cuisine = cuisine.strip().casefold() if cuisine and cuisine.strip() else None

    # Fetch shops + inventory in city
    shops = list(
        db.execute(
            select(Shop)
            .where(Shop.city == resolved_city)
            .order_by(Shop.id.asc())
            .options(joinedload(Shop.inventory_items).joinedload(ShopInventory.product))
        )
        .unique()
        .scalars()
        .all()
    )

    candidates: list[HotelSearchResultOut] = []
    catalog_names_cf: set[str] = set()
    query_tokens = [t for t in _ml_tokens(query) if len(t) > 2 and t not in _STOP_WORDS]

    for shop in shops:
        if not is_hospitality_shop(shop.category, shop.specialties):
            continue
        catalog_names_cf.add(shop.name.casefold().strip())
        invs = sorted(shop.inventory_items, key=lambda x: x.id)
        profile = build_shop_profile(shop, invs, now=reference_time)

        dist_km = haversine_km(lat, lng, shop.lat, shop.lng) if (lat is not None and lng is not None and shop.lat is not None and shop.lng is not None) else None
        eta_min = estimate_eta_min(dist_km)

        # Build menu items & dish match tracking
        menu_items: list[HotelMenuItemOut] = []
        matched_dish_names: list[str] = []
        menu_text_parts: list[str] = []
        for inv in invs:
            prod = inv.product
            item_blob = f"{prod.name} {prod.category} {prod.description}".casefold()
            menu_text_parts.append(item_blob)
            is_match = any(_dish_matches_text(dk, item_blob) for dk in intent.dish_keywords)
            if not is_match and query_tokens:
                is_match = any(qt in item_blob for qt in query_tokens if qt not in {"veg", "non", "budget", "family", "hygienic", "clean"})
            if is_match:
                matched_dish_names.append(prod.name)
            menu_items.append(
                HotelMenuItemOut(
                    inventory_id=inv.id,
                    product_id=inv.product_id,
                    sku=prod.sku,
                    name=prod.name,
                    unit=prod.unit,
                    category=prod.category,
                    description=prod.description,
                    unit_price=inv.unit_price,
                    available_qty=max(0, inv.on_hand_qty - inv.reserved_qty),
                    ordering_allowed=orderable(shop.category) and orderable(prod.category),
                    is_match=is_match,
                )
            )
        menu_items.sort(key=lambda m: (not m.is_match, m.unit_price, m.name))

        full_blob = " ".join(
            [
                shop.name,
                shop.address,
                shop.category,
                shop.specialties or "",
                " ".join(profile["cuisines"]),
                " ".join(profile["highlights"]),
                " ".join(menu_text_parts),
            ]
        ).casefold()

        # Hard filters
        if eff_veg and not profile["is_veg"]:
            continue
        if eff_non_veg and profile["is_veg"]:
            continue
        if eff_price_tier and profile["price_tier"] != eff_price_tier:
            continue
        if eff_family and not profile["family_friendly"]:
            continue
        if eff_hygienic and not profile["hygienic"]:
            continue
        if eff_ac and not profile["ac_dining"]:
            continue
        if eff_open_now and not profile["is_open"]:
            continue
        if eff_min_rating is not None and profile["rating"] < eff_min_rating:
            continue
        if max_distance_km is not None and dist_km is not None and dist_km > max_distance_km:
            continue
        if eff_cuisine and not any(eff_cuisine in c.casefold() for c in profile["cuisines"]) and eff_cuisine not in full_blob:
            continue
        if eff_category and shop.category.lower() != eff_category:
            # In South India "hotel" and "restaurant" are used interchangeably in natural language.
            # Honor strict category filtering when explicitly passed via the API `category` param.
            if category is not None or not (eff_category in {"hotel", "restaurant"} and shop.category.lower() in {"hotel", "restaurant"}):
                continue

        # Relevance scoring & match reasons
        relevance = 0.0
        reasons: list[str] = []

        if eff_veg and profile["is_veg"]:
            relevance += 2.5
            reasons.append("Pure vegetarian match")
        if eff_non_veg and not profile["is_veg"]:
            relevance += 2.5
            reasons.append("Non-veg options available")
        if eff_price_tier and profile["price_tier"] == eff_price_tier:
            relevance += 2.0
            reasons.append(f"{eff_price_tier.title()}-friendly pricing")
        if eff_family and profile["family_friendly"]:
            relevance += 2.0
            reasons.append("Family-friendly dining")
        if eff_hygienic and profile["hygienic"]:
            relevance += 1.5
            reasons.append("Hygienic kitchen")
        if eff_ac and profile["ac_dining"]:
            relevance += 1.5
            reasons.append("AC dining available")

        if matched_dish_names:
            relevance += 3.5 + min(2.0, len(matched_dish_names) * 0.5)
            preview = ", ".join(matched_dish_names[:2])
            reasons.append(f"Dish match: {preview}")
        elif intent.dish_keywords:
            # No menu match for requested dish — lower relevance heavily
            relevance -= 2.5

        cuisine_hits = [c for c in intent.cuisines if c.casefold() in full_blob]
        if cuisine_hits:
            relevance += 2.0
            reasons.append(f"Cuisine: {', '.join(cuisine_hits)}")

        if intent.area_hint and intent.area_hint.casefold() in f"{profile['area']} {shop.address}".casefold():
            relevance += 2.5
            reasons.append(f"Located in {intent.area_hint}")

        # Direct token hits in shop name/specialties
        if query_tokens:
            name_hits = sum(1 for qt in query_tokens if qt in shop.name.casefold())
            if name_hits:
                relevance += name_hits * 2.0

        cf_score = _compute_customer_friendly_score(
            rating=profile["rating"],
            review_count=profile["review_count"],
            price_tier=profile["price_tier"],
            family_friendly=profile["family_friendly"],
            hygienic=profile["hygienic"],
            ac_dining=profile["ac_dining"],
            dine_in=profile["dine_in"],
            quick_pickup=profile["quick_pickup"],
            is_open=profile["is_open"],
            distance_km=dist_km,
            is_catalog_orderable=orderable(shop.category) and bool(menu_items),
            relevance_score=max(0.0, relevance),
        )

        if eff_customer_friendly and cf_score < 75:
            continue

        if dist_km is not None and dist_km <= 2.0:
            reasons.append(f"Nearby ({dist_km:.2f} km)")
        if cf_score >= 85:
            reasons.append(f"High customer-friendly score ({cf_score}/100)")
        if not reasons:
            reasons.append(f"Rated {profile['rating']:.1f}★ in {profile['area'] or resolved_city}")

        candidates.append(
            HotelSearchResultOut(
                id=f"catalog:{shop.id}",
                shop_id=shop.id,
                name=shop.name,
                address=shop.address,
                area=profile["area"],
                city=shop.city,
                pin_code=shop.pin_code,
                category=shop.category,
                cuisines=profile["cuisines"],
                lat=shop.lat,
                lng=shop.lng,
                distance_km=dist_km,
                estimated_eta_min=eta_min,
                rating=profile["rating"],
                review_count=profile["review_count"],
                customer_friendly_score=cf_score,
                price_tier=profile["price_tier"],
                price_symbol=profile["price_symbol"],
                avg_item_price=profile["avg_item_price"],
                is_veg=profile["is_veg"],
                family_friendly=profile["family_friendly"],
                hygienic=profile["hygienic"],
                ac_dining=profile["ac_dining"],
                dine_in=profile["dine_in"],
                is_open=profile["is_open"],
                open_hours=profile["open_hours"],
                highlights=profile["highlights"],
                match_reasons=list(dict.fromkeys(reasons)),
                specialties=profile["specialties"],
                source="catalog",
                orderable=orderable(shop.category) and bool(menu_items),
                relevance_score=round(max(0.0, relevance), 2),
                rank_score=0.0,
                menu_items=menu_items,
            )
        )

    # Optionally enrich with Google Places API (New) when configured
    places_status = "skipped"
    if include_external_places:
        external_places, places_status = fetch_google_places_hotels(
            city=resolved_city,
            query=query or "hotels and restaurants",
            lat=lat,
            lng=lng,
        )
        for place in external_places:
            pname = (place.get("name") or "").strip()
            if not pname or pname.casefold() in catalog_names_cf:
                continue
            p_lat, p_lng = place.get("lat"), place.get("lng")
            dist_km = haversine_km(lat, lng, p_lat, p_lng) if (lat is not None and lng is not None and p_lat is not None and p_lng is not None) else None
            p_blob = f"{pname} {place.get('summary', '')} {place.get('raw_type', '')}".casefold()
            p_is_veg = ("pure veg" in p_blob or "vegetarian" in p_blob) and "non-veg" not in p_blob
            p_family = "family" in p_blob
            p_hygienic = "clean" in p_blob or "hygien" in p_blob
            p_tier = place.get("price_tier", "moderate")
            p_open = bool(place.get("is_open", True))
            p_rating = float(place.get("rating") or 4.0)
            p_reviews = int(place.get("review_count") or 0)

            if eff_veg and not p_is_veg:
                continue
            if eff_price_tier and p_tier != eff_price_tier:
                continue
            if eff_family and not p_family:
                continue
            if eff_open_now and not p_open:
                continue
            if eff_min_rating is not None and p_rating < eff_min_rating:
                continue
            if max_distance_km is not None and dist_km is not None and dist_km > max_distance_km:
                continue

            highlights = ["Discovery Only"]
            if p_is_veg:
                highlights.append("Pure Veg")
            if p_family:
                highlights.append("Family-Friendly")
            if p_tier == "budget":
                highlights.append("Budget-Friendly")
            cf_score = _compute_customer_friendly_score(
                rating=p_rating,
                review_count=p_reviews,
                price_tier=p_tier,
                family_friendly=p_family,
                hygienic=p_hygienic,
                ac_dining=False,
                dine_in=True,
                quick_pickup=False,
                is_open=p_open,
                distance_km=dist_km,
                is_catalog_orderable=False,
                relevance_score=1.0,
            )
            candidates.append(
                HotelSearchResultOut(
                    id=place["id"],
                    shop_id=None,
                    name=pname,
                    address=place.get("address", ""),
                    area=place.get("area", ""),
                    city=resolved_city,
                    pin_code=None,
                    category=place.get("category", "restaurant"),
                    cuisines=[place.get("raw_type", "restaurant").title()],
                    lat=p_lat,
                    lng=p_lng,
                    distance_km=dist_km,
                    estimated_eta_min=estimate_eta_min(dist_km),
                    rating=p_rating,
                    review_count=p_reviews,
                    customer_friendly_score=cf_score,
                    price_tier=p_tier,  # type: ignore[arg-type]
                    price_symbol=price_symbol_for(p_tier),
                    avg_item_price=None,
                    is_veg=p_is_veg,
                    family_friendly=p_family,
                    hygienic=p_hygienic,
                    ac_dining=False,
                    dine_in=True,
                    is_open=p_open,
                    open_hours="Check live hours",
                    highlights=highlights,
                    match_reasons=["External Google Places match", f"Rated {p_rating:.1f}★"],
                    specialties=[place.get("summary")] if place.get("summary") else [],
                    source="places",
                    orderable=False,
                    relevance_score=1.0,
                    rank_score=0.0,
                    menu_items=[],
                )
            )

    # When user requested specific dish keywords, keep only matching catalog venues
    # (never return unrelated tiffin shops/bakeries for "biryani" just because they are open).
    if intent.dish_keywords:
        candidates = [
            r for r in candidates
            if r.source == "places" or any(m.is_match for m in r.menu_items)
        ]

    # Compute final composite rank_score
    for r in candidates:
        if r.distance_km is None:
            proximity = 50.0
        else:
            proximity = max(0.0, 100.0 - r.distance_km * 12.0)
        rel_norm = min(100.0, r.relevance_score * 12.0)
        if intent.nearest_requested:
            rank = 0.45 * proximity + 0.25 * r.customer_friendly_score + 0.20 * rel_norm + (10.0 if r.is_open else 0.0)
        else:
            rank = 0.35 * r.customer_friendly_score + 0.25 * rel_norm + 0.25 * proximity + (10.0 if r.is_open else 0.0) + (5.0 if r.orderable else 0.0)
        r.rank_score = round(rank, 2)

    # Apply requested sort order
    if sort_by == "nearest":
        candidates.sort(key=lambda r: (r.distance_km if r.distance_km is not None else float("inf"), -r.customer_friendly_score, -r.rating, r.name))
    elif sort_by == "rating":
        candidates.sort(key=lambda r: (-r.rating, -r.customer_friendly_score, r.distance_km if r.distance_km is not None else float("inf"), r.name))
    elif sort_by == "customer_friendly":
        candidates.sort(key=lambda r: (-r.customer_friendly_score, -r.rating, r.distance_km if r.distance_km is not None else float("inf"), r.name))
    elif sort_by == "budget":
        candidates.sort(key=lambda r: (_PRICE_TIER_RANK.get(r.price_tier, 9), float(r.avg_item_price) if r.avg_item_price is not None else 9999.0, r.distance_km if r.distance_km is not None else float("inf"), -r.customer_friendly_score))
    else:
        candidates.sort(key=lambda r: (-r.rank_score, r.distance_km if r.distance_km is not None else float("inf"), -r.customer_friendly_score, r.name))

    results = candidates[:limit]

    # Add closest-match badge to the top nearby result when coordinates are present
    if lat is not None and lng is not None and results:
        closest = min((r for r in results if r.distance_km is not None), key=lambda r: r.distance_km or float("inf"), default=None)
        if closest is not None and closest.distance_km is not None:
            tag = f"Closest match ({closest.distance_km:.2f} km)"
            if tag not in closest.match_reasons:
                closest.match_reasons.insert(0, tag)

    applied_filters: dict[str, Any] = {"sort_by": sort_by}
    if eff_veg:
        applied_filters["veg_only"] = True
    if eff_non_veg:
        applied_filters["dietary"] = "non_veg"
    if eff_price_tier:
        applied_filters["price_tier"] = eff_price_tier
    if eff_family:
        applied_filters["family_friendly"] = True
    if eff_customer_friendly:
        applied_filters["customer_friendly"] = True
    if eff_hygienic:
        applied_filters["hygienic"] = True
    if eff_ac:
        applied_filters["ac_dining"] = True
    if eff_open_now:
        applied_filters["open_now"] = True
    if eff_min_rating is not None:
        applied_filters["min_rating"] = eff_min_rating
    if max_distance_km is not None:
        applied_filters["max_distance_km"] = max_distance_km
    if eff_cuisine:
        applied_filters["cuisine"] = cuisine
    if eff_category:
        applied_filters["category"] = eff_category

    clarifications: list[str] = []
    if not results:
        active_labels = [k.replace("_", " ") for k in applied_filters if k != "sort_by"]
        if active_labels:
            clarifications.append(
                f"No exact hotels or restaurants matched ({', '.join(active_labels)}). Try relaxing a filter or broadening your search."
            )
        else:
            clarifications.append(
                "No hotels or restaurants matched your query. Try searching for veg hotel, biryani, idli dosa tiffin, or family restaurant."
            )
        if intent.open_now:
            clarifications.append("Some partner kitchens may be closed right now — try turning off Open Now.")
    elif (lat is None or lng is None) and intent.nearest_requested:
        clarifications.append("Share your delivery pin or coordinates for exact distance and nearest-first ranking.")

    if results:
        top = results[0]
        if top.distance_km is not None and (sort_by == "nearest" or intent.nearest_requested):
            dist_note = f" Nearest match: {top.name} ({top.distance_km:.2f} km)."
        elif top.distance_km is not None:
            dist_note = f" Top pick: {top.name} ({top.distance_km:.2f} km)."
        else:
            dist_note = f" Top pick: {top.name}."
        ai_summary = f"Found {len(results)} customer-friendly hotels & restaurants for '{intent.summary}'.{dist_note}"
    else:
        ai_summary = f"No matching hotels & restaurants found for '{intent.summary}' in {resolved_city}."

    return HotelSearchResponse(
        query=query,
        city=resolved_city,
        user_lat=lat,
        user_lng=lng,
        ai_summary=ai_summary,
        parsed_intent=intent,
        results=results,
        total_results=len(results),
        applied_filters=applied_filters,
        clarifications=clarifications,
        extraction_mode=extraction_mode,
        fallback_used=fallback_used,
        places_provider_status=places_status,
    )
