"""
main.py - CLI entry point for the Telegram Channel Migrator.

Run with:
    python main.py

Menu options:
  1. Start migration from scratch
  2. Resume migration (from last processed message)
  3. Test a single message
  4. Show stats
  5. Retry failed messages
  6. Fetch from bot link & upload
     Usage: /upload <channel_id_or_username> <t.me_link>
     Example:
       /upload -1002799973013 https://t.me/RJ_Files_Bot?start=Z2V0LTQ5OTA...
       /upload @mychannel     https://t.me/SomeBot?start=abc123
  0. Exit
"""

import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from config import validate_config, DRY_RUN
from database import init_db, get_all_stats, reset_stats, STAT_SCANNED, STAT_COPIED, STAT_SKIPPED, STAT_FAILED, STAT_BYTES
from logger import log
from session_manager import get_authenticated_client
import migrator
from bot_fetcher import fetch_and_upload, batch_fetch_and_upload


BANNER = """
╔══════════════════════════════════════════════════════════════╗
║          Telegram Channel Migrator  (Telethon)               ║
╚══════════════════════════════════════════════════════════════╝
"""

MENU = """
  [1] Start migration        (from the beginning)
  [2] Resume migration       (continue from last position)
  [3] Test single message
  [4] Show stats
  [5] Retry failed messages
  [6] Fetch from bot link & upload
  [0] Exit
"""

BOT_FETCH_HELP = """
  ── Fetch from bot link & upload ─────────────────────────────────────────
  Command format:
    /upload <destination> <link>

  <destination> can be:
    • A numeric channel/user ID  (e.g. -1002799973013)
    • A username                 (e.g. @mychannel)

  <link> is the Telegram bot start link, e.g.:
    https://t.me/RJ_Files_Bot?start=Z2V0LTQ5OTA3Njc2Mzc3Njk4Mi01MDAwNzg5MjU5NTMyNDE

  To upload multiple links to the same destination, enter one per line.
  When done, type an empty line or "done".

  Examples:
    /upload -1002799973013 https://t.me/RJ_Files_Bot?start=Z2V0...
    /upload @myprivatechannel https://t.me/FileBot?start=abc123
  ─────────────────────────────────────────────────────────────────────────
"""


def show_stats() -> None:
    stats = get_all_stats()
    print()
    print("── Migration Stats ─────────────────────────")
    print(f"  Total Scanned  : {stats.get(STAT_SCANNED, 0)}")
    print(f"  Forwarded/Sent : {stats.get(STAT_COPIED, 0)}")
    print(f"  Skipped        : {stats.get(STAT_SKIPPED, 0)}")
    print(f"  Failed         : {stats.get(STAT_FAILED, 0)}")
    bytes_total = stats.get(STAT_BYTES, 0)
    print(f"  Bytes handled  : {bytes_total / (1024 * 1024):.2f} MB")
    print("────────────────────────────────────────────")
    print()


def _parse_upload_command(line: str) -> tuple[str, str] | None:
    """
    Parse '/upload <destination> <link>' and return (destination, link).
    Returns None if the line is not a valid /upload command.
    """
    line = line.strip()
    if not line.lower().startswith("/upload"):
        return None
    parts = line.split(None, 2)  # ['/upload', '<dest>', '<link>']
    if len(parts) < 3:
        print("  Usage: /upload <destination> <link>")
        return None
    return parts[1], parts[2]


async def handle_bot_fetch(client) -> None:
    """Interactive handler for option [6]."""
    print(BOT_FETCH_HELP)

    # Ask for destination first, separately
    dest = input("  Where to upload? (channel ID or @username): ").strip()
    if not dest:
        print("  Cancelled.")
        return

    print(f"\n  Destination: {dest}")
    print("  Now enter bot links one per line.")
    print("  Format each line as:  /upload <destination> <link>")
    print("  OR just paste the link directly (destination above will be used).")
    print("  Enter empty line when done.\n")

    links: list[str] = []
    while True:
        raw = input("  Link (or /upload dest link): ").strip()
        if not raw:
            break

        if raw.lower() in ("done", "exit", "q"):
            break

        if raw.lower().startswith("/upload"):
            parsed = _parse_upload_command(raw)
            if parsed:
                # Override destination with the per-command one
                cmd_dest, cmd_link = parsed
                log.info("[BOT] Processing immediately: %s -> %s", cmd_link, cmd_dest)
                await fetch_and_upload(client, cmd_dest, cmd_link)
        elif raw.startswith("http") or raw.startswith("t.me"):
            links.append(raw)
            print(f"  Added. Total queued: {len(links)}")
        else:
            print("  Not recognised — paste a full https://t.me/... link.")

    if links:
        print(f"\n  Processing {len(links)} link(s) → {dest}\n")
        await batch_fetch_and_upload(client, dest, links)
    elif not any(raw.lower().startswith("/upload") for raw in []):
        print("  No links queued.")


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
        if choice in ("1", "2", "3", "5", "6") and client is None:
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

        elif choice == "6":
            await handle_bot_fetch(client)

        elif choice == "0":
            print("\n  Goodbye!\n")
            if client:
                await client.disconnect()
            break

        else:
            # Also accept direct /upload commands from the main prompt
            if choice.lower().startswith("/upload"):
                if client is None:
                    print("\n  Connecting to Telegram …")
                    try:
                        client = await get_authenticated_client()
                    except Exception as exc:
                        print(f"\n[ERROR] Could not connect: {exc}\n")
                        continue
                parsed = _parse_upload_command(choice)
                if parsed:
                    dest, link = parsed
                    await fetch_and_upload(client, dest, link)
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
