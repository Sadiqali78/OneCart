"""API routers package."""

from app.routers import admin, auth, cart, catalog, courier, documents, notifications, orders, payments

__all__ = [
    "admin",
    "auth",
    "cart",
    "catalog",
    "courier",
    "documents",
    "notifications",
    "orders",
    "payments",
]
