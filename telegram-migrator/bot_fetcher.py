"""
bot_fetcher.py - Fetch a file from a Telegram bot start link and upload it
to a specified channel or user.

How it works
------------
1. Parse a link like https://t.me/BotName?start=PAYLOAD
2. Send /start PAYLOAD to the bot
3. Poll the bot's responses for up to WAIT_SECONDS seconds
4. Download the first media reply received
5. Upload the file to the destination channel/user
6. Clean up the temp file

Usage (from main.py menu or directly)
--------------------------------------
    from bot_fetcher import fetch_and_upload
    await fetch_and_upload(client, destination, "https://t.me/RJ_Files_Bot?start=Z2V0...")

Command syntax in menu:
    /upload <channel_id_or_username> <t.me_link>
    /upload -1001234567890 https://t.me/RJ_Files_Bot?start=...
    /upload @mychannel       https://t.me/SomeBot?start=abc123
"""

import asyncio
import os
import re
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from typing import Optional

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.tl.types import Message

from config import TEMP_DIR, MAX_RETRIES, DELAY_BETWEEN_UPLOADS
from logger import log

# How long to wait for the bot to reply (seconds)
WAIT_SECONDS = 60
# How often to poll for new messages (seconds)
POLL_INTERVAL = 2


def parse_bot_link(link: str) -> tuple[str, str]:
    """
    Parse a t.me bot start link and return (bot_username, start_param).

    Supported formats:
      https://t.me/BotName?start=PAYLOAD
      https://t.me/BotName/start/PAYLOAD   (less common)
      t.me/BotName?start=PAYLOAD           (no scheme)
    """
    link = link.strip()
    if not link.startswith("http"):
        link = "https://" + link

    parsed = urlparse(link)
    path_parts = [p for p in parsed.path.split("/") if p]

    if not path_parts:
        raise ValueError(f"Cannot parse bot link: {link}")

    bot_username = path_parts[0]  # e.g. "RJ_Files_Bot"

    # Try query string first: ?start=PAYLOAD
    qs = parse_qs(parsed.query)
    if "start" in qs:
        start_param = qs["start"][0]
    elif len(path_parts) >= 3 and path_parts[1].lower() == "start":
        # Path-style: /BotName/start/PAYLOAD
        start_param = path_parts[2]
    else:
        # No start param — just open the bot
        start_param = ""

    return bot_username, start_param


def _resolve_destination(dest: str):
    """Convert numeric destination string to int; leave username/link as str."""
    try:
        return int(dest)
    except ValueError:
        return dest


async def _wait_for_bot_reply(
    client: TelegramClient,
    bot,
    after_msg_id: int,
) -> Optional[Message]:
    """
    Poll the bot's chat for a new message containing media.
    Returns the first media message received within WAIT_SECONDS.
    """
    log.info("[BOT] Waiting up to %d seconds for bot reply …", WAIT_SECONDS)
    elapsed = 0
    while elapsed < WAIT_SECONDS:
        await asyncio.sleep(POLL_INTERVAL)
        elapsed += POLL_INTERVAL
        msgs = await client.get_messages(bot, limit=5)
        for m in msgs:
            if m.id > after_msg_id and m.media:
                log.info("[BOT] Bot replied with media (msg_id=%d)", m.id)
                return m
            if m.id > after_msg_id and m.text:
                # Some bots send text before the file — log but keep waiting
                log.debug("[BOT] Bot sent text (waiting for file): %s", m.text[:80])
    return None


async def fetch_and_upload(
    client: TelegramClient,
    destination: str,
    link: str,
) -> bool:
    """
    Full pipeline: parse link → trigger bot → download file → upload to dest.
    Returns True on success, False on failure.
    """
    # ── 1. Parse the link ─────────────────────────────────────────────────────
    try:
        bot_username, start_param = parse_bot_link(link)
    except ValueError as exc:
        log.error("[BOT] Invalid link: %s", exc)
        return False

    log.info("[BOT] Bot: @%s  |  Param: %s", bot_username, start_param or "(none)")

    # ── 2. Resolve entities ───────────────────────────────────────────────────
    try:
        bot = await client.get_entity(bot_username)
        dest = await client.get_entity(_resolve_destination(destination))
    except Exception as exc:
        log.error("[BOT] Could not resolve bot or destination: %s", exc)
        return False

    # ── 3. Get the last message ID before we trigger the bot ─────────────────
    existing = await client.get_messages(bot, limit=1)
    last_id = existing[0].id if existing else 0

    # ── 4. Send /start PARAM to the bot ──────────────────────────────────────
    try:
        cmd = f"/start {start_param}" if start_param else "/start"
        await client.send_message(bot, cmd)
        log.info("[BOT] Sent: %s", cmd)
    except FloodWaitError as e:
        log.warning("[FLOODWAIT] Sleeping %d seconds …", e.seconds)
        await asyncio.sleep(e.seconds + 1)
        await client.send_message(bot, cmd)
    except Exception as exc:
        log.error("[BOT] Failed to send start command: %s", exc)
        return False

    # ── 5. Wait for bot to send a file ───────────────────────────────────────
    reply = await _wait_for_bot_reply(client, bot, last_id)
    if reply is None:
        log.error("[BOT] No media received from bot within %d seconds", WAIT_SECONDS)
        return False

    # ── 6. Download the file ─────────────────────────────────────────────────
    tmp = Path(TEMP_DIR)
    tmp.mkdir(parents=True, exist_ok=True)

    log.info("[DOWNLOAD] Downloading file from bot reply …")
    file_path: Optional[str] = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            file_path = await client.download_media(reply, file=str(tmp) + "/")
            if file_path:
                size_mb = Path(file_path).stat().st_size / (1024 * 1024)
                log.info("[DOWNLOAD] Saved to %s (%.2f MB)", file_path, size_mb)
                break
        except FloodWaitError as e:
            log.warning("[FLOODWAIT] Sleeping %d seconds …", e.seconds)
            await asyncio.sleep(e.seconds + 1)
        except Exception as exc:
            log.error("[DOWNLOAD] Attempt %d failed: %s", attempt, exc)
            await asyncio.sleep(2 ** attempt)

    if not file_path:
        log.error("[BOT] Download failed after %d attempts", MAX_RETRIES)
        return False

    # ── 7. Upload to destination ──────────────────────────────────────────────
    log.info("[UPLOAD] Uploading to %s …", destination)
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            sent = await client.send_file(
                dest,
                file=file_path,
                supports_streaming=True,
                force_document=False,
            )
            log.info("[UPLOAD] Done! dest_msg_id=%d", sent.id)
            break
        except FloodWaitError as e:
            log.warning("[FLOODWAIT] Sleeping %d seconds …", e.seconds)
            await asyncio.sleep(e.seconds + 1)
        except Exception as exc:
            log.error("[UPLOAD] Attempt %d failed: %s", attempt, exc)
            if attempt == MAX_RETRIES:
                log.error("[FAILED] Upload failed after all retries. File kept at: %s", file_path)
                return False
            await asyncio.sleep(2 ** attempt)

    # ── 8. Clean up temp file ─────────────────────────────────────────────────
    try:
        Path(file_path).unlink()
        log.debug("[CLEANUP] Deleted temp file: %s", file_path)
    except OSError:
        pass

    return True


async def batch_fetch_and_upload(
    client: TelegramClient,
    destination: str,
    links: list[str],
) -> None:
    """
    Process a list of bot links one after another, uploading each to destination.
    """
    total = len(links)
    ok = 0
    for i, link in enumerate(links, 1):
        log.info("[BATCH] Task %d/%d: %s", i, total, link)
        success = await fetch_and_upload(client, destination, link)
        if success:
            ok += 1
        await asyncio.sleep(DELAY_BETWEEN_UPLOADS)

    log.info("[BATCH] Done. %d/%d succeeded.", ok, total)
