"""
config.py - Configuration loader from .env file.
All settings are read from environment variables (populated via python-dotenv).
"""

import os
from dotenv import load_dotenv

load_dotenv()


def get_env(key: str, default=None, required: bool = False):
    """Read an environment variable with optional default and required check."""
    val = os.environ.get(key, default)
    if required and (val is None or val == ""):
        raise EnvironmentError(
            f"Required environment variable '{key}' is not set. "
            f"Please check your .env file."
        )
    return val


def get_bool(key: str, default: bool = False) -> bool:
    val = get_env(key, str(default))
    return val.strip().lower() in ("1", "true", "yes", "on")


def get_int(key: str, default: int = 0) -> int:
    val = get_env(key, str(default))
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def get_float(key: str, default: float = 0.0) -> float:
    val = get_env(key, str(default))
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


# ── Telegram API credentials ──────────────────────────────────────────────────
API_ID: int = get_int("API_ID", required=False)
API_HASH: str = get_env("API_HASH", default="", required=False)
STRING_SESSION: str = get_env("STRING_SESSION", default="")
PHONE: str = get_env("PHONE", default="")

# ── Channel settings ──────────────────────────────────────────────────────────
SOURCE_CHANNEL: str = get_env("SOURCE_CHANNEL", default="", required=False)
DEST_CHANNEL: str = get_env("DEST_CHANNEL", default="", required=False)

# ── Caption behaviour ─────────────────────────────────────────────────────────
KEEP_CAPTION: bool = get_bool("KEEP_CAPTION", default=True)
COPY_TEXT_MESSAGES: bool = get_bool("COPY_TEXT_MESSAGES", default=False)

# Caption cleaning – comma-separated list of exact words/patterns to strip
CAPTION_BLACKLIST: list[str] = [
    w.strip()
    for w in get_env("CAPTION_BLACKLIST", default="").split(",")
    if w.strip()
]

# ── Run mode ──────────────────────────────────────────────────────────────────
DRY_RUN: bool = get_bool("DRY_RUN", default=False)
LIMIT: int = get_int("LIMIT", default=0)           # 0 = no limit
START_FROM_MESSAGE_ID: int = get_int("START_FROM_MESSAGE_ID", default=0)
END_AT_MESSAGE_ID: int = get_int("END_AT_MESSAGE_ID", default=0)

# ── Reliability ───────────────────────────────────────────────────────────────
DELAY_BETWEEN_UPLOADS: float = get_float("DELAY_BETWEEN_UPLOADS", default=2.0)
MAX_RETRIES: int = get_int("MAX_RETRIES", default=3)

# ── Storage ───────────────────────────────────────────────────────────────────
TEMP_DIR: str = get_env("TEMP_DIR", default="./tmp_media")
DB_PATH: str = get_env("DB_PATH", default="migration.db")
LOG_FILE: str = get_env("LOG_FILE", default="migration.log")


def validate_config() -> None:
    """Raise early if critical config is missing."""
    errors = []
    if not API_ID:
        errors.append("API_ID is not set or is 0")
    if not API_HASH:
        errors.append("API_HASH is not set")
    if not STRING_SESSION and not PHONE:
        errors.append("Either STRING_SESSION or PHONE must be set")
    if not SOURCE_CHANNEL:
        errors.append("SOURCE_CHANNEL is not set")
    if not DEST_CHANNEL:
        errors.append("DEST_CHANNEL is not set")
    if errors:
        raise EnvironmentError(
            "Configuration errors:\n  " + "\n  ".join(errors)
        )
