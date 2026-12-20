"""SQLAlchemy engine, session factory, and declarative base."""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Base ORM class for all OneCart OMS models."""


_engine = None
_session_factory = None
_configured_url: str | None = None


def get_engine():
    """Return a cached SQLAlchemy engine for the current DATABASE_URL."""
    global _engine, _session_factory, _configured_url
    url = get_settings().database_url
    if _engine is None or _configured_url != url:
        _engine = create_engine(url, pool_pre_ping=True, future=True)
        _session_factory = sessionmaker(
            bind=_engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
        _configured_url = url
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the bound SessionLocal factory."""
    get_engine()
    assert _session_factory is not None
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session."""
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()
