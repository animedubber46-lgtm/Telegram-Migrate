"""
run_migration.py - Headless migration runner (no interactive menu).
Automatically resumes from the last processed message.
Designed for VPS / background workflow use.

Also runs the live command listener so /addtask and /upload work
in any chat, even after the migration finishes.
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
from command_handler import register_handlers


async def _run_migration(client) -> None:
    """Run migration and log completion; does not raise."""
    try:
        await migrator.migrate(client)
        log.info("[MIGRATION] All messages processed. Command listener still active.")
    except Exception as exc:
        log.exception("[MIGRATION] Fatal error during migration: %s", exc)


async def main():
    log.info("=" * 60)
    log.info("Telegram Channel Migrator — starting")
    if DRY_RUN:
        log.info("DRY_RUN mode: no messages will be sent")
    log.info("=" * 60)

    validate_config()
    init_db()

    client = await get_authenticated_client()

    # Register /addtask, /upload, /tasks, /cleartasks handlers
    register_handlers(client)
    log.info("[CMD] Live command listener active — /addtask /upload /tasks /cleartasks")

    try:
        # Start migration as a background task so the event loop stays alive
        # for incoming commands even after migration completes.
        migration_task = asyncio.create_task(_run_migration(client))

        # Keep running until disconnected (handles incoming commands)
        await client.run_until_disconnected()

        # If we get here, client was disconnected externally
        migration_task.cancel()
        await asyncio.gather(migration_task, return_exceptions=True)
    finally:
        if client.is_connected():
            await client.disconnect()
        log.info("Disconnected. Session ended.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Interrupted by user. Progress has been saved.")
        sys.exit(0)
    except Exception as exc:
        log.exception("Fatal error: %s", exc)
        sys.exit(1)
