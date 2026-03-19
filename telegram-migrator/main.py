"""
main.py - CLI entry point for the Telegram Channel Migrator.

Run with:
    python main.py

The interactive menu lets you:
  1. Start migration from scratch
  2. Resume migration (from last processed message)
  3. Test a single message
  4. Show stats
  5. Retry failed messages
  0. Exit
"""

import asyncio
import sys
import os

# Ensure the migrator package root is on sys.path when invoked directly
sys.path.insert(0, os.path.dirname(__file__))

from config import validate_config, DRY_RUN
from database import init_db, get_all_stats, reset_stats, STAT_SCANNED, STAT_COPIED, STAT_SKIPPED, STAT_FAILED, STAT_BYTES
from logger import log
from session_manager import get_authenticated_client
import migrator


BANNER = """
╔══════════════════════════════════════════════════════════╗
║         Telegram Channel Migrator  (Telethon)            ║
╚══════════════════════════════════════════════════════════╝
"""

MENU = """
  [1] Start migration  (resets progress tracking)
  [2] Resume migration (continues from last position)
  [3] Test single message
  [4] Show stats
  [5] Retry failed messages
  [0] Exit
"""


def show_stats() -> None:
    stats = get_all_stats()
    print()
    print("── Migration Stats ─────────────────────────")
    print(f"  Total Scanned : {stats.get(STAT_SCANNED, 0)}")
    print(f"  Copied        : {stats.get(STAT_COPIED, 0)}")
    print(f"  Skipped       : {stats.get(STAT_SKIPPED, 0)}")
    print(f"  Failed        : {stats.get(STAT_FAILED, 0)}")
    bytes_total = stats.get(STAT_BYTES, 0)
    print(f"  Bytes handled : {bytes_total / (1024 * 1024):.2f} MB")
    print("────────────────────────────────────────────")
    print()


async def run_menu() -> None:
    print(BANNER)

    if DRY_RUN:
        print("  ⚠  DRY_RUN mode is ENABLED – no messages will actually be sent.\n")

    try:
        validate_config()
    except EnvironmentError as exc:
        print(f"\n[ERROR] {exc}\n")
        sys.exit(1)

    init_db()
    client = None

    while True:
        print(MENU)
        choice = input("  Enter option: ").strip()

        # ── Lazy connect ──────────────────────────────────────────────────────
        if choice in ("1", "2", "3", "5") and client is None:
            print("\n  Connecting to Telegram …")
            try:
                client = await get_authenticated_client()
            except Exception as exc:
                print(f"\n[ERROR] Could not connect: {exc}\n")
                continue

        if choice == "1":
            confirm = input(
                "\n  This will start migration from the beginning.\n"
                "  Stats will be reset (processed message tracking is preserved).\n"
                "  Continue? [y/N]: "
            ).strip().lower()
            if confirm == "y":
                reset_stats()
                log.info("Starting migration …")
                await migrator.migrate(client)
                show_stats()

        elif choice == "2":
            log.info("Resuming migration from last position …")
            await migrator.migrate(client)
            show_stats()

        elif choice == "3":
            raw = input("\n  Enter source message ID to test: ").strip()
            if raw.isdigit():
                await migrator.test_single_message(client, int(raw))
            else:
                print("  Invalid message ID.")

        elif choice == "4":
            show_stats()

        elif choice == "5":
            log.info("Retrying failed messages …")
            await migrator.retry_failed(client)
            show_stats()

        elif choice == "0":
            print("\n  Goodbye!\n")
            if client:
                await client.disconnect()
            break

        else:
            print("  Unknown option, please try again.")


def main() -> None:
    try:
        asyncio.run(run_menu())
    except KeyboardInterrupt:
        print("\n\n  Interrupted by user. Progress has been saved.\n")
        sys.exit(0)


if __name__ == "__main__":
    main()
