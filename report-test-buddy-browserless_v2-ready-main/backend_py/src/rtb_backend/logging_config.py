"""Logging configuration shared by FastAPI and the worker.

httpx/httpcore INFO messages include complete request URLs. Browserless uses a token query
parameter, so transport libraries must never log request URLs at the application's INFO
level. Application ``rtb.*`` logs remain INFO.
"""

from __future__ import annotations

import logging
import sys


def configure_api_logging() -> None:
    logging.basicConfig(level=logging.INFO)
    configure_http_transport_logging()


def configure_worker_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    configure_http_transport_logging()


def configure_http_transport_logging() -> None:
    for name in ("httpx", "httpcore"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.WARNING)
        # The named logger's explicit level wins even if a caller/root is INFO.
        logger.propagate = True
