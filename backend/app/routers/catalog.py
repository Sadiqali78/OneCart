"""Catalog endpoints for shops, products, and inventory availability."""

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.models import Product, Shop, ShopInventory, User, UserRole
from app.schemas import (
    AiChatRequest,
    AiChatResponse,
    AiSearchRequest,
    AiSearchResponse,
    CatalogItemOut,
    HotelSearchRequest,
    HotelSearchResponse,
    ProductDetailOut,
    ProductOfferOut,
    ShopCatalogOut,
)
from app.security import require_role
from app.services.discovery import discover_places, zones, orderable
from app.services.ai_search import run_ai_chat, run_ai_hotel_search, run_ai_multi_store_search

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog"])


@router.post("/ai-search", response_model=AiSearchResponse)
def ai_multi_store_search(
    req: AiSearchRequest,
    _: User = Depends(require_role(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> AiSearchResponse:
    """AI natural-language search connecting products across multiple shops into a checkout-ready bundle."""
    return run_ai_multi_store_search(db, query=req.query, city=req.city,
                                   delivery_pin=req.delivery_pin, lat=req.lat, lng=req.lng)


@router.post("/ai-chat", response_model=AiChatResponse)
def ai_chat(
    req: AiChatRequest,
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> AiChatResponse:
    """Unified customer AI chat for natural-language shopping, quotes, fee explanations, and own-order Q&A."""
    return run_ai_chat(
        db,
        customer=customer,
        message=req.message,
        city=req.city,
        delivery_pin=req.delivery_pin,
        lat=req.lat,
        lng=req.lng,
        order_id=req.order_id,
    )


@router.post("/ai-hotels", response_model=HotelSearchResponse)
def ai_hotel_search_post(
    req: HotelSearchRequest,
    _: User = Depends(require_role(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> HotelSearchResponse:
    """AI nearest customer-friendly hotel & restaurant search supporting English, Tamil, and Tanglish."""
    return run_ai_hotel_search(
        db,
        query=req.query,
        city=req.city,
        delivery_pin=req.delivery_pin,
        lat=req.lat,
        lng=req.lng,
        veg_only=req.veg_only,
        budget_only=req.budget_only,
        price_tier=req.price_tier,
        family_friendly=req.family_friendly,
        customer_friendly=req.customer_friendly,
        open_now=req.open_now,
        min_rating=req.min_rating,
        max_distance_km=req.max_distance_km,
        cuisine=req.cuisine,
        category=req.category,
        sort_by=req.sort_by,
        include_external_places=req.include_external_places,
        limit=req.limit,
    )


@router.get("/ai-hotels", response_model=HotelSearchResponse)
def ai_hotel_search_get(
    query: str = Query(default="", max_length=1000),
    city: str | None = None,
    delivery_pin: str | None = Query(default=None, min_length=4, max_length=16),
    lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    veg_only: bool = False,
    budget_only: bool = False,
    price_tier: str | None = Query(default=None, pattern="^(budget|moderate|premium)$"),
    family_friendly: bool = False,
    customer_friendly: bool = False,
    open_now: bool = False,
    min_rating: float | None = Query(default=None, ge=1.0, le=5.0),
    max_distance_km: float | None = Query(default=None, gt=0.0, le=100.0),
    cuisine: str | None = Query(default=None, max_length=80),
    category: str | None = Query(default=None, pattern="^(hotel|restaurant|cafe|bakery)$"),
    sort_by: str = Query(default="smart", pattern="^(smart|nearest|rating|customer_friendly|budget)$"),
    include_external_places: bool = True,
    limit: int = Query(default=15, ge=1, le=50),
    _: User = Depends(require_role(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> HotelSearchResponse:
    """GET variant for AI nearest customer-friendly hotel & restaurant search."""
    return run_ai_hotel_search(
        db,
        query=query,
        city=city,
        delivery_pin=delivery_pin,
        lat=lat,
        lng=lng,
        veg_only=veg_only,
        budget_only=budget_only,
        price_tier=price_tier,  # type: ignore[arg-type]
        family_friendly=family_friendly,
        customer_friendly=customer_friendly,
        open_now=open_now,
        min_rating=min_rating,
        max_distance_km=max_distance_km,
        cuisine=cuisine,
        category=category,  # type: ignore[arg-type]
        sort_by=sort_by,  # type: ignore[arg-type]
        include_external_places=include_external_places,
        limit=limit,
    )


@router.get("/shops", response_model=list[ShopCatalogOut])
def list_shops(
    _: User = Depends(require_role(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[ShopCatalogOut]:
    """Return all shops with available catalog inventory."""
    shops = list(
        db.execute(
            select(Shop)
            .order_by(Shop.id.asc())
            .options(joinedload(Shop.inventory_items).joinedload(ShopInventory.product))
        )
        .unique()
        .scalars()
        .all()
    )
    out: list[ShopCatalogOut] = []
    for shop in shops:
        items = [
            CatalogItemOut(
                inventory_id=inv.id,
                product_id=inv.product_id,
                sku=inv.product.sku,
                name=inv.product.name,
                unit=inv.product.unit,
                category=inv.product.category,
                description=inv.product.description,
                unit_price=inv.unit_price,
                available_qty=max(0, inv.on_hand_qty - inv.reserved_qty),
                ordering_allowed=orderable(shop.category) and orderable(inv.product.category),
            )
            for inv in sorted(shop.inventory_items, key=lambda x: x.id)
        ]
        out.append(
            ShopCatalogOut(
                id=shop.id,
                name=shop.name,
                address=shop.address,
                pin_code=shop.pin_code,
                city=shop.city,
                category=shop.category,
                ordering_allowed=orderable(shop.category),
                items=items,
            )
        )
    return out


@router.get("/products", response_model=list[ProductDetailOut])
def list_products(
    _: User = Depends(require_role(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> list[ProductDetailOut]:
    """Return product catalog with shop-level offers and stock availability."""
    products = list(db.execute(select(Product).order_by(Product.id.asc())).scalars().all())
    inventories = list(
        db.execute(
            select(ShopInventory).options(joinedload(ShopInventory.shop)).order_by(ShopInventory.id.asc())
        )
        .scalars()
        .all()
    )
    offers_by_prod: dict[int, list[ProductOfferOut]] = {}
    for inv in inventories:
        offers_by_prod.setdefault(inv.product_id, []).append(
            ProductOfferOut(
                inventory_id=inv.id,
                shop_id=inv.shop_id,
                shop_name=inv.shop.name,
                shop_address=inv.shop.address,
                unit_price=inv.unit_price,
                available_qty=max(0, inv.on_hand_qty - inv.reserved_qty),
            )
        )

    return [
        ProductDetailOut(
            id=p.id,
            sku=p.sku,
            name=p.name,
            unit=p.unit,
            category=p.category,
            description=p.description,
            offers=offers_by_prod.get(p.id, []),
        )
        for p in products
    ]


@router.get("/products/{product_id}", response_model=ProductDetailOut)
def get_product_detail(
    product_id: int,
    _: User = Depends(require_role(UserRole.CUSTOMER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> ProductDetailOut:
    """Return single product details with shop offers."""
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    inventories = list(
        db.execute(
            select(ShopInventory)
            .where(ShopInventory.product_id == product.id)
            .options(joinedload(ShopInventory.shop))
            .order_by(ShopInventory.id.asc())
        )
        .scalars()
        .all()
    )
    return ProductDetailOut(
        id=product.id,
        sku=product.sku,
        name=product.name,
        unit=product.unit,
        category=product.category,
        description=product.description,
        offers=[
            ProductOfferOut(
                inventory_id=inv.id,
                shop_id=inv.shop_id,
                shop_name=inv.shop.name,
                shop_address=inv.shop.address,
                unit_price=inv.unit_price,
                available_qty=max(0, inv.on_hand_qty - inv.reserved_qty),
            )
            for inv in inventories
        ],
    )


@router.get("/zones")
def get_zones(_: User = Depends(require_role(UserRole.CUSTOMER, UserRole.ADMIN))):
    return zones()


@router.get("/places")
def get_places(city: str = "Coimbatore", query: str = "", lat: float | None = None, lng: float | None = None,
               _: User = Depends(require_role(UserRole.CUSTOMER, UserRole.ADMIN)), db: Session = Depends(get_db)):
    return discover_places(db, city, query, lat, lng)


@router.post("/intake")
def intake(file: UploadFile = File(...), _: User = Depends(require_role(UserRole.CUSTOMER))):
    from app.services.intake import MAX_BYTES, extract_upload
    return extract_upload(file.file.read(MAX_BYTES + 1), file.filename or "request", file.content_type or "application/octet-stream")
