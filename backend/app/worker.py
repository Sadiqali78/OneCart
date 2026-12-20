"""Durable PostgreSQL-backed dispatch worker for OneCart OMS."""

from __future__ import annotations

import logging
import signal
import time

from app.config import get_settings
from app.db import get_session_factory
from app.services.dispatch import run_dispatch_cycle
from app.services.notifications import dispatch_push

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("onecart.worker")

_running = True


def _handle_stop(signum, _frame) -> None:
    global _running
    logger.info("Received signal %s; shutting down dispatch worker...", signum)
    _running = False


def main() -> None:
    """Run the polling dispatch loop against PostgreSQL."""
    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    settings = get_settings()
    session_factory = get_session_factory()
    logger.info(
        "Dispatch worker started (poll=%.2fs, offer_ttl=%ds)",
        settings.dispatch_poll_interval_seconds,
        settings.dispatch_offer_ttl_seconds,
    )

    while _running:
        db = session_factory()
        try:
            result = run_dispatch_cycle(db)
            dispatch_push(db)
            if result["expired"] or result["offered"]:
                logger.info("Dispatch cycle: %s", result)
        except Exception:
            logger.exception("Dispatch worker cycle failed")
            db.rollback()
        finally:
            db.close()

        time.sleep(settings.dispatch_poll_interval_seconds)


if __name__ == "__main__":
    main()
