"""
run_migration.py - Headless migration runner (no interactive menu).
Automatically resumes from the last processed message.
Designed for VPS / background workflow use.
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from config import validate_config, DRY_RUN
from database import init_db
from logger import log
from session_manager import get_authenticated_client
import migrator


async def main():
    log.info("=" * 60)
    log.info("Telegram Channel Migrator — starting")
    if DRY_RUN:
        log.info("DRY_RUN mode: no messages will be sent")
    log.info("=" * 60)

    validate_config()
    init_db()

    client = await get_authenticated_client()
    try:
        await migrator.migrate(client)
    finally:
        await client.disconnect()
        log.info("Disconnected. Migration session ended.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Interrupted by user. Progress has been saved.")
        sys.exit(0)
    except Exception as exc:
        log.exception("Fatal error: %s", exc)
        sys.exit(1)
