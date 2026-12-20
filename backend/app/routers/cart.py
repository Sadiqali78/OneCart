"""Persistent customer cart endpoints powered by the Pricing Engine."""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.models import Cart, CartItem, ShopInventory, User, UserRole
from app.schemas import CartItemOut, CartItemUpdateRequest, CartOut, QuoteRequest
from app.security import require_role
from app.services.discovery import ensure_orderable
from app.services.pricing import compute_pricing_breakdown

router = APIRouter(prefix="/api/v1/cart", tags=["cart"])


def _get_or_create_cart(db: Session, customer_id: int) -> Cart:
    cart = db.scalar(
        select(Cart)
        .where(Cart.customer_id == customer_id)
        .options(
            joinedload(Cart.items).joinedload(CartItem.inventory).joinedload(ShopInventory.shop),
            joinedload(Cart.items).joinedload(CartItem.inventory).joinedload(ShopInventory.product),
        )
    )
    if cart is None:
        cart = Cart(customer_id=customer_id)
        db.add(cart)
        db.flush()
    return cart


def _serialize_cart(db: Session, cart: Cart) -> CartOut:
    items_out: list[CartItemOut] = []
    subtotal = Decimal("0.00")
    shop_ids: set[int] = set()
    for item in cart.items:
        inv = item.inventory
        line_total = (Decimal(inv.unit_price) * item.quantity).quantize(Decimal("0.01"))
        subtotal += line_total
        shop_ids.add(inv.shop_id)
        items_out.append(
            CartItemOut(
                inventory_id=inv.id,
                shop_id=inv.shop_id,
                shop_name=inv.shop.name,
                product_id=inv.product_id,
                sku=inv.product.sku,
                product_name=inv.product.name,
                unit=inv.product.unit,
                quantity=item.quantity,
                unit_price=Decimal(inv.unit_price),
                line_total=line_total,
                available_qty=max(0, inv.on_hand_qty - inv.reserved_qty),
            )
        )

    shop_count = len(shop_ids)
    pricing = compute_pricing_breakdown(db, items_subtotal=subtotal, shop_count=shop_count)
    return CartOut(
        items=items_out,
        shop_count=shop_count,
        can_checkout=bool(items_out) and all(i.available_qty >= i.quantity for i in items_out),
        pricing=pricing,
    )


@router.get("", response_model=CartOut)
def get_cart(
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> CartOut:
    """Return customer's current cart with live delivery & platform fee pricing."""
    db.scalar(select(User.id).where(User.id == customer.id).with_for_update())
    cart = _get_or_create_cart(db, customer.id)
    result = _serialize_cart(db, cart)
    db.commit()
    return result


@router.put("/items", response_model=CartOut)
def upsert_cart_item(
    req: CartItemUpdateRequest,
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> CartOut:
    """Add, update, or remove (quantity=0) an item in the customer's cart."""
    db.scalar(select(User.id).where(User.id == customer.id).with_for_update())
    inv = db.get(ShopInventory, req.inventory_id)
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Catalog item not found")

    if req.quantity > 0:
        ensure_orderable(inv)
    if req.quantity > 0 and (inv.on_hand_qty - inv.reserved_qty) < req.quantity:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Requested quantity exceeds available stock")

    cart = _get_or_create_cart(db, customer.id)
    existing = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.inventory_id == inv.id)
    )
    if req.quantity == 0:
        if existing is not None:
            db.delete(existing)
    elif existing is not None:
        existing.quantity = req.quantity
    else:
        db.add(CartItem(cart_id=cart.id, inventory_id=inv.id, quantity=req.quantity))

    db.commit()
    db.expire_all()
    refreshed = _get_or_create_cart(db, customer.id)
    return _serialize_cart(db, refreshed)


@router.delete("", response_model=CartOut)
def clear_cart(
    customer: User = Depends(require_role(UserRole.CUSTOMER)),
    db: Session = Depends(get_db),
) -> CartOut:
    """Remove all items from the customer's cart."""
    db.scalar(select(User.id).where(User.id == customer.id).with_for_update())
    cart = _get_or_create_cart(db, customer.id)
    for item in list(cart.items):
        db.delete(item)
    db.commit()
    db.expire_all()
    refreshed = _get_or_create_cart(db, customer.id)
    return _serialize_cart(db, refreshed)


@router.put("/basket", response_model=CartOut)
def replace_basket(req: QuoteRequest, customer: User = Depends(require_role(UserRole.CUSTOMER)), db: Session = Depends(get_db)):
    from app.services.orders import calculate_quote
    db.scalar(select(User.id).where(User.id == customer.id).with_for_update())
    calculate_quote(db, req.items)
    cart = _get_or_create_cart(db, customer.id)
    quantities = {}
    for item in req.items:
        quantities[item.inventory_id] = quantities.get(item.inventory_id, 0) + item.quantity
    existing = {item.inventory_id: item for item in cart.items}
    for inventory_id, item in existing.items():
        if inventory_id not in quantities:
            db.delete(item)
        else:
            item.quantity = quantities.pop(inventory_id)
    for inventory_id, quantity in quantities.items():
        db.add(CartItem(cart_id=cart.id, inventory_id=inventory_id, quantity=quantity))
    db.commit()
    db.expire_all()
    return _serialize_cart(db, _get_or_create_cart(db, customer.id))
