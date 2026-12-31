"""One-shot physical expiry enforcement for diagnostic fixtures and traces."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence

from app.config import get_settings
from app.database import create_db_engine
from app.retention_service import DEFAULT_BATCH_SIZE, purge_expired

logger = logging.getLogger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--once",
        action="store_true",
        help="purge one bounded series of expired batches and exit",
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    arguments = parser.parse_args(argv)
    if not arguments.once:
        parser.error("--once is required; no retention daemon is provided")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    engine = create_db_engine(get_settings())
    try:
        counts = purge_expired(engine=engine, batch_size=arguments.batch_size)
    finally:
        engine.dispose()
    # Counts only: resource IDs, reasons, actors, and payloads are never logged.
    logger.info(
        "Retention expiry completed: fixtures=%d traces=%d",
        counts["fixture"],
        counts["trace"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
