"""Logging setup: every AI step is written to logs/pawpal_ai.log."""

import logging
import os

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
LOG_FILE = os.path.join(LOG_DIR, "pawpal_ai.log")


def setup_logging(level=logging.INFO):
    """Configure the 'pawpal_ai' logger once and return it."""
    logger = logging.getLogger("pawpal_ai")
    if logger.handlers:
        return logger
    logger.setLevel(level)
    os.makedirs(LOG_DIR, exist_ok=True)
    handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger
