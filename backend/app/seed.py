"""Idempotent seed data for OneCart OMS local development and demo flows."""

from __future__ import annotations

from decimal import Decimal
import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AccountStatus, PricingConfig, Product, Shop, ShopInventory, User, UserRole, utcnow
from app.security import hash_password, normalize_phone


def ensure_seed_data(db: Session) -> None:
    """Populate demo users, pricing config, shops, products, and inventory if missing."""
    if os.getenv("ENVIRONMENT", "development").lower() == "production":
        return
    demo_password = os.getenv("SEED_DEMO_PASSWORD", "onecart-pass")

    users_spec = [
        ("Asha Customer", "customer1@onecart.local", "+919800000101", UserRole.CUSTOMER, True),
        ("Vikram Customer", "customer2@onecart.local", "+919800000102", UserRole.CUSTOMER, True),
        ("Rohan Courier", "courier1@onecart.local", "+919800000201", UserRole.COURIER, True),
        ("Meera Courier", "courier2@onecart.local", "+919800000202", UserRole.COURIER, False),
        ("Ops Admin", "admin@onecart.local", "+919800000301", UserRole.ADMIN, True),
    ]
    for full_name, email, phone, role, is_available in users_spec:
        phone_norm = normalize_phone(phone)
        existing = db.scalar(select(User).where(User.email == email))
        if existing is None:
            db.add(
                User(
                    full_name=full_name,
                    email=email,
                    phone=phone_norm,
                    phone_normalized=phone_norm,
                    phone_verified_at=utcnow(),
                    password_hash=hash_password(demo_password),
                    role=role,
                    account_status=AccountStatus.ACTIVE,
                    is_available=is_available,
                )
            )
        else:
            if not existing.phone:
                existing.phone = phone_norm
            if not existing.phone_normalized:
                conflict = db.scalar(
                    select(User.id).where(User.phone_normalized == phone_norm, User.id != existing.id)
                )
                if conflict is None:
                    existing.phone_normalized = phone_norm
                    existing.phone_verified_at = existing.phone_verified_at or utcnow()

    active_pricing = db.scalar(select(PricingConfig).where(PricingConfig.is_active.is_(True)))
    if active_pricing is None:
        db.add(
            PricingConfig(
                name="default",
                base_delivery_fee=Decimal("30.00"),
                extra_shop_fee=Decimal("15.00"),
                platform_fee_percent=Decimal("5.00"),
                min_platform_fee=Decimal("10.00"),
                tax_percent=Decimal("5.00"),
                free_delivery_threshold=Decimal("999.00"),
                is_active=True,
            )
        )

    shops_spec = [
        ("FreshMart Groceries", "12 DB Road, RS Puram, Coimbatore", "641002"),
        ("GreenLeaf Bakery & Pantry", "48 NSR Road, Saibaba Colony, Coimbatore", "641011"),
        ("DailyCare Pharmacy", "9 Cross Cut Road, Gandhipuram, Coimbatore", "641012"),
        ("Annapoorna Pure Veg Bhavan", "24 DB Road, RS Puram, Coimbatore", "641002"),
        ("Saravana Family Tiffin & Hotel", "112 NSR Road, Saibaba Colony, Coimbatore", "641011"),
        ("Madurai Mess & Biryani House", "64 Race Course Road, Coimbatore", "641018"),
        ("Kaveri Grand Family Hotel", "88 Cross Cut Road, Gandhipuram, Coimbatore", "641012"),
        ("Nizam's Royal Courtyard", "15 Avinashi Road, Peelamedu, Coimbatore", "641004"),
        ("Dakshin Coastal Spice Cafe", "31 Race Course, Coimbatore", "641018"),
        ("IndianOil Fuel Point", "210 Avinashi Road, Peelamedu, Coimbatore", "641004"),
    ]
    shop_meta = {
        "FreshMart Groceries": ("grocery", "Coimbatore", 11.0068, 76.9548, "Organic milk, fresh produce"),
        "GreenLeaf Bakery & Pantry": ("bakery", "Coimbatore", 11.0249, 76.9445, "Sourdough bread, filter coffee"),
        "DailyCare Pharmacy": ("pharmacy", "Coimbatore", 11.0168, 76.9558, "Electrolytes, hygiene products"),
        "Annapoorna Pure Veg Bhavan": (
            "hotel",
            "Coimbatore",
            11.0086,
            76.9516,
            "Pure Veg, South Indian Tiffin, Family-Friendly, Hygienic Kitchen, AC Dining, Dosa, Idli, Meals, Kumbakonam Kaapi",
        ),
        "Saravana Family Tiffin & Hotel": (
            "restaurant",
            "Coimbatore",
            11.0235,
            76.9462,
            "Pure Veg, Family-Friendly, Hygienic Kitchen, South Indian, Quick Pickup, Uthappam, Mini Tiffin, Pongal, Sambar Rice",
        ),
        "Madurai Mess & Biryani House": (
            "restaurant",
            "Coimbatore",
            11.0002,
            76.9718,
            "Budget-Friendly, Non-Veg, Biryani, Chettinad, South Indian, Quick Pickup, Parotta, Kari Dosa, Open Late",
        ),
        "Kaveri Grand Family Hotel": (
            "hotel",
            "Coimbatore",
            11.0183,
            76.9682,
            "Family-Friendly, AC Dining, Pure Veg, Hygienic Kitchen, Dine-In, North Indian, South Indian, Paneer, Thali, Parking",
        ),
        "Nizam's Royal Courtyard": (
            "restaurant",
            "Coimbatore",
            11.0283,
            77.0273,
            "AC Dining, Family-Friendly, Hygienic Kitchen, Biryani, North Indian, Mughlai, Non-Veg, Dine-In, Veg Options",
        ),
        "Dakshin Coastal Spice Cafe": (
            "cafe",
            "Coimbatore",
            11.0046,
            76.9661,
            "AC Dining, Quick Pickup, Hygienic Kitchen, South Indian, Seafood, Coastal, Non-Veg, Veg Options, Snacks, Appam",
        ),
        "IndianOil Fuel Point": (
            "fuel",
            "Coimbatore",
            11.0265,
            77.0185,
            "Petrol, Fuel Can Pickup, Nearby Bunk, Quick Errand, Peelamedu, Avinashi Road",
        ),
    }
    shops_by_name: dict[str, Shop] = {}
    for name, address, pin_code in shops_spec:
        shop = db.scalar(select(Shop).where(Shop.name == name))
        if shop is None:
            shop = Shop(name=name, address=address, pin_code=pin_code)
            db.add(shop)
            db.flush()
        cat, city, lat, lng, specialties = shop_meta[name]
        # Idempotently keep seeded shop locations synced to Coimbatore without breaking existing IDs/orders.
        shop.address = address
        shop.pin_code = pin_code
        shop.city = city
        shop.category = cat
        shop.lat = lat
        shop.lng = lng
        shop.specialties = specialties
        shops_by_name[name] = shop

    products_spec = [
        ("SKU-MILK-1L", "Organic Milk", "1 L", "Dairy", "Farm-fresh A2 organic whole milk.", "FreshMart Groceries", Decimal("65.00")),
        ("SKU-WATER-1L", "Packaged Drinking Water", "1 L", "Beverages", "Chilled BIS-certified drinking water bottle.", "FreshMart Groceries", Decimal("20.00")),
        ("SKU-APPLE-1KG", "Fresh Apples", "1 kg", "Produce", "Crisp Himalayan apples, handpicked.", "FreshMart Groceries", Decimal("180.00")),
        ("SKU-PETROL-1L", "Petrol Fuel Can", "1 L", "Fuel", "1 litre petrol errand pickup from nearby fuel station.", "IndianOil Fuel Point", Decimal("102.00")),
        ("SKU-EGGS-6", "Brown Eggs", "6 pack", "Dairy", "Free-range brown eggs.", "FreshMart Groceries", Decimal("75.00")),
        ("SKU-BREAD-LOAF", "Sourdough Bread", "1 loaf", "Bakery", "Artisanal slow-fermented sourdough loaf.", "GreenLeaf Bakery & Pantry", Decimal("120.00")),
        ("SKU-COFFEE-250G", "Filter Coffee", "250 g", "Beverages", "Chikmagalur single-estate roast & chicory blend.", "GreenLeaf Bakery & Pantry", Decimal("240.00")),
        ("SKU-OIL-500ML", "Cold Pressed Olive Oil", "500 ml", "Pantry", "Extra virgin cold-pressed cooking oil.", "GreenLeaf Bakery & Pantry", Decimal("490.00")),
        ("SKU-ELEC-4", "Electrolytes Pack", "4 sachets", "Pharmacy", "Oral rehydration salts with vitamin C.", "DailyCare Pharmacy", Decimal("90.00")),
        ("SKU-SAN-200ML", "Hand Sanitizer", "200 ml", "Pharmacy", "70% isopropyl alcohol gel sanitizer.", "DailyCare Pharmacy", Decimal("110.00")),
        # Annapoorna Pure Veg Bhavan (keep names distinct from milk/bread/coffee/electrolytes for backwards-compatible ai-search)
        ("SKU-HOT-IDLI", "Steamed Idli Plate", "2 pcs", "Tiffin", "Soft fluffy steamed idli served with hot sambar and coconut chutney.", "Annapoorna Pure Veg Bhavan", Decimal("45.00")),
        ("SKU-HOT-DOSA", "Ghee Roast Dosa", "1 pc", "Tiffin", "Crispy golden ghee roast dosa with sambar and three chutneys.", "Annapoorna Pure Veg Bhavan", Decimal("95.00")),
        ("SKU-HOT-PONGAL", "Ven Pongal Combo", "1 bowl", "Tiffin", "Comforting pepper-ghee ven pongal with crispy vada and chutney.", "Annapoorna Pure Veg Bhavan", Decimal("85.00")),
        ("SKU-HOT-MEALS-V", "South Indian Veg Meals", "1 meal", "Meals", "Traditional banana-leaf saapadu with rice, sambar, rasam, kootu, poriyal, and payasam.", "Annapoorna Pure Veg Bhavan", Decimal("140.00")),
        ("SKU-HOT-KAAPI", "Kumbakonam Degree Kaapi", "1 cup", "Beverages", "Authentic frothy South Indian filter coffee decoction served hot.", "Annapoorna Pure Veg Bhavan", Decimal("40.00")),
        # Saravana Family Tiffin & Hotel
        ("SKU-HOT-MINITF", "Mini Tiffin Feast", "1 plate", "Tiffin", "Family favourite combo with idli, mini masala dosa, pongal, and sweet kesari.", "Saravana Family Tiffin & Hotel", Decimal("120.00")),
        ("SKU-HOT-UTHAP", "Onion Uthappam", "1 pc", "Tiffin", "Thick golden uthappam topped with shallots, coriander, and green chilli.", "Saravana Family Tiffin & Hotel", Decimal("80.00")),
        ("SKU-HOT-SAMB", "Sambar Rice Bowl", "1 bowl", "Meals", "Homestyle Tamil sambar saapadu tempered with ghee and roasted appalam.", "Saravana Family Tiffin & Hotel", Decimal("110.00")),
        ("SKU-HOT-CURDR", "Tempered Curd Rice", "1 bowl", "Meals", "Cooling dahi rice finished with pomegranate, curry leaves, and pickle.", "Saravana Family Tiffin & Hotel", Decimal("90.00")),
        # Madurai Mess & Biryani House
        ("SKU-HOT-CBIR", "Madurai Chicken Biryani", "1 pack", "Biryani", "Aromatic seeraga samba chicken biryani with brinjal gravy and raita.", "Madurai Mess & Biryani House", Decimal("190.00")),
        ("SKU-HOT-MBIR", "Seeraga Samba Mutton Biryani", "1 pack", "Biryani", "Slow-cooked tender mutton dum biryani in authentic Madurai spices.", "Madurai Mess & Biryani House", Decimal("290.00")),
        ("SKU-HOT-PAROT", "Bun Parotta Set", "2 pcs", "Tiffin", "Flaky layered Madurai bun parotta served with spicy salna.", "Madurai Mess & Biryani House", Decimal("95.00")),
        ("SKU-HOT-VBIR", "Kuska Veg Biryani", "1 pack", "Biryani", "Fragrant spiced biryani rice served with veg kurma and raita.", "Madurai Mess & Biryani House", Decimal("130.00")),
        # Kaveri Grand Family Hotel
        ("SKU-HOT-THALI", "Grand Family Veg Thali", "1 thali", "Meals", "Deluxe pure veg AC dine-in thali with paneer curry, dal, pulav, sweet, and papad.", "Kaveri Grand Family Hotel", Decimal("240.00")),
        ("SKU-HOT-PBM", "Paneer Butter Masala Bowl", "1 bowl", "North Indian", "Creamy tomato-cashew gravy with soft malai paneer cubes.", "Kaveri Grand Family Hotel", Decimal("220.00")),
        ("SKU-HOT-NAAN", "Butter Naan Basket", "2 pcs", "North Indian", "Tandoor-charred soft butter naan brushed with cultured ghee.", "Kaveri Grand Family Hotel", Decimal("110.00")),
        ("SKU-HOT-ROTD", "Rava Masala Dosa", "1 pc", "Tiffin", "Lacy semolina roast dosa stuffed with spiced potato masala.", "Kaveri Grand Family Hotel", Decimal("130.00")),
        # Nizam's Royal Courtyard
        ("SKU-HOT-HYDBIR", "Hyderabadi Dum Chicken Biryani", "1 handi", "Biryani", "Saffron basmati kacchi dum biryani with mirchi ka salan.", "Nizam's Royal Courtyard", Decimal("310.00")),
        ("SKU-HOT-PANBIR", "Paneer Tikka Biryani", "1 handi", "Biryani", "Char-grilled paneer tikka layered in spiced dum basmati rice.", "Nizam's Royal Courtyard", Decimal("260.00")),
        ("SKU-HOT-KULCHA", "Tandoori Roti & Dal Tadka", "1 combo", "North Indian", "Whole wheat tandoori roti combo with smoky yellow dal tadka.", "Nizam's Royal Courtyard", Decimal("195.00")),
        # Dakshin Coastal Spice Cafe
        ("SKU-HOT-APPAM", "Appam with Veg Stew", "2 pcs", "Tiffin", "Lacy fermented rice hoppers paired with mild coconut vegetable stew.", "Dakshin Coastal Spice Cafe", Decimal("150.00")),
        ("SKU-HOT-FISH", "Coastal Fish Curry Meal", "1 meal", "Meals", "Tangy tamarind coastal fish curry served with steamed matta rice and fry.", "Dakshin Coastal Spice Cafe", Decimal("280.00")),
        ("SKU-HOT-BAJJI", "Crispy Banana Bajji Plate", "4 pcs", "Snacks", "Evening tea-time raw banana fritters with spicy tomato chutney.", "Dakshin Coastal Spice Cafe", Decimal("70.00")),
        ("SKU-HOT-CHAAS", "Spiced Neer Mor", "1 bottle", "Beverages", "Chilled buttermilk infused with ginger, green chilli, and curry leaf.", "Dakshin Coastal Spice Cafe", Decimal("45.00")),
    ]
    for sku, name, unit, category, description, shop_name, price in products_spec:
        product = db.scalar(select(Product).where(Product.sku == sku))
        if product is None:
            product = Product(sku=sku, name=name, unit=unit, category=category, description=description)
            db.add(product)
            db.flush()

        shop = shops_by_name[shop_name]
        inv = db.scalar(
            select(ShopInventory).where(
                ShopInventory.shop_id == shop.id,
                ShopInventory.product_id == product.id,
            )
        )
        if inv is None:
            db.add(
                ShopInventory(
                    shop_id=shop.id,
                    product_id=product.id,
                    unit_price=price,
                    on_hand_qty=100,
                    reserved_qty=0,
                )
            )

    db.commit()


if __name__ == "__main__":
    from app.db import get_session_factory

    session = get_session_factory()()
    try:
        ensure_seed_data(session)
        print("Seed data ensured successfully.")
    finally:
        session.close()
