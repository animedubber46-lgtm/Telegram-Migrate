"""
logger.py - Dual-output logger (console + rotating file).
Provides a single shared logger instance used throughout the project.
"""

import logging
import sys
from logging.handlers import RotatingFileHandler

from config import LOG_FILE

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_logger: logging.Logger | None = None


def get_logger(name: str = "migrator") -> logging.Logger:
    """Return (or lazily create) the shared logger."""
    global _logger
    if _logger is not None:
        return _logger

    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)

    # Console handler – INFO and above
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
    logger.addHandler(console_handler)

    # Rotating file handler – DEBUG and above (keeps last 5 × 10 MB)
    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
    logger.addHandler(file_handler)

    # Prevent propagation to the root logger
    logger.propagate = False

    _logger = logger
    return logger


# Convenience re-export so callers can do:  from logger import log
log = get_logger()
