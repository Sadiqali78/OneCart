"""FastAPI entry point for OneCart OMS."""

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from sqlalchemy import inspect

from app.config import get_settings
from app.db import get_engine, get_session_factory
from app.routers import admin, auth, cart, catalog, courier, documents, notifications, orders, payments
from app.seed import ensure_seed_data

logger = logging.getLogger("onecart.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Ensure demo seed data exists when database schema is already migrated."""
    try:
        engine = get_engine()
        if inspect(engine).has_table("users"):
            db = get_session_factory()()
            try:
                ensure_seed_data(db)
            finally:
                db.close()
    except Exception as exc:
        logger.warning("Skipping startup seed check: %s", exc)
    yield


settings = get_settings()
app = FastAPI(title="OneCart OMS API", version="0.3.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(catalog.router)
app.include_router(cart.router)
app.include_router(orders.router)
app.include_router(payments.router)
app.include_router(courier.router)
app.include_router(documents.router)
app.include_router(admin.router)
app.include_router(notifications.router)


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    """Open the interactive API documentation."""
    return RedirectResponse(url="/docs")


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    """Liveness endpoint."""
    get_settings()
    return {"status": "ok"}
