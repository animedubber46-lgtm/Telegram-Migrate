"""
migrator.py - Core migration engine.

Forwards messages from SOURCE_CHANNEL to DEST_CHANNEL using Telegram's
native forward API with hide_author=True so no "Forwarded from" tag appears.
No downloading or uploading — much faster and no disk usage.

Key design decisions
--------------------
• Uses iter_messages(reverse=True) so we always walk oldest → newest.
• Albums (grouped_id) are forwarded together in one batch call.
• FloodWaitError is caught and sleeps exactly the required seconds.
• Every forwarded message ID is recorded in SQLite for resume support.
• Chunked processing: we never hold the full message list in memory.
"""

import asyncio
from typing import Optional

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.tl.types import Message

import database as db
from config import (
    SOURCE_CHANNEL,
    DEST_CHANNEL,
    COPY_TEXT_MESSAGES,
    DRY_RUN,
    LIMIT,
    START_FROM_MESSAGE_ID,
    END_AT_MESSAGE_ID,
    DELAY_BETWEEN_UPLOADS,
    MAX_RETRIES,
)
from logger import log

# How many message IDs to forward in one API call (Telegram allows up to 100)
FORWARD_BATCH = 100


def _resolve_channel(ch: str):
    """Convert a numeric channel string to int; leave usernames/links as str."""
    try:
        return int(ch)
    except ValueError:
        return ch


def _has_media(msg: Message) -> bool:
    return msg.media is not None


async def _sleep_floodwait(seconds: int) -> None:
    log.warning("[FLOODWAIT] Sleeping %d seconds as requested by Telegram.", seconds)
    await asyncio.sleep(seconds + 1)


async def _forward(
    client: TelegramClient,
    source,
    dest,
    msg_ids: list[int],
) -> Optional[list[Message]]:
    """
    Forward a list of message IDs from source to dest with hide_author=True.
    Returns the list of forwarded Message objects, or None on total failure.
    """
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            result = await client.forward_messages(
                entity=dest,
                messages=msg_ids,
                from_peer=source,
                drop_author=True,   # removes "Forwarded from ..." header
            )
            # Telethon returns a list or a single message
            if not isinstance(result, list):
                result = [result]
            return result
        except FloodWaitError as e:
            await _sleep_floodwait(e.seconds)
        except Exception as exc:
            log.error(
                "[FORWARD] ids=%s attempt=%d failed: %s", msg_ids, attempt, exc
            )
            await asyncio.sleep(2 ** attempt)
    return None


async def _process_message(
    client: TelegramClient,
    source,
    dest,
    msg: Message,
) -> None:
    """Forward a single non-album message."""
    src_id = msg.id

    if db.is_processed(src_id):
        log.info("[SKIP] msg_id=%d already processed", src_id)
        db.increment_stat(db.STAT_SKIPPED)
        return

    # Skip messages without media unless COPY_TEXT_MESSAGES is enabled
    if not _has_media(msg) and not COPY_TEXT_MESSAGES:
        log.info("[SKIP] msg_id=%d no media", src_id)
        db.increment_stat(db.STAT_SKIPPED)
        db.mark_processed(src_id, None, status="skipped")
        return

    log.info("[FORWARD] msg_id=%d", src_id)
    db.increment_stat(db.STAT_SCANNED)

    if DRY_RUN:
        log.info("[DRY_RUN] Would forward msg_id=%d", src_id)
        db.mark_processed(src_id, None, status="dry_run")
        db.increment_stat(db.STAT_COPIED)
        return

    result = await _forward(client, source, dest, [src_id])

    if result is None:
        log.error("[FAILED] msg_id=%d forward failed after retries", src_id)
        db.record_failure(src_id, "Forward failed after retries")
        db.mark_processed(src_id, None, status="failed")
        db.increment_stat(db.STAT_FAILED)
        return

    sent = result[0]
    db.mark_processed(src_id, sent.id, status="ok")
    db.increment_stat(db.STAT_COPIED)


async def _process_album(
    client: TelegramClient,
    source,
    dest,
    messages: list[Message],
) -> None:
    """Forward an album (grouped media) as a single batch."""
    unprocessed = [m for m in messages if not db.is_processed(m.id)]
    if not unprocessed:
        log.info("[SKIP] album already processed: %s", [m.id for m in messages])
        db.increment_stat(db.STAT_SKIPPED, len(messages))
        return

    ids = [m.id for m in unprocessed]
    log.info("[FORWARD] album ids=%s", ids)
    db.increment_stat(db.STAT_SCANNED, len(ids))

    if DRY_RUN:
        for m in unprocessed:
            log.info("[DRY_RUN] Would forward album part msg_id=%d", m.id)
            db.mark_processed(m.id, None, status="dry_run")
            db.increment_stat(db.STAT_COPIED)
        return

    result = await _forward(client, source, dest, ids)

    if result is None:
        for m in unprocessed:
            log.error("[FAILED] album msg_id=%d forward failed", m.id)
            db.record_failure(m.id, "Album forward failed after retries")
            db.mark_processed(m.id, None, status="failed")
            db.increment_stat(db.STAT_FAILED)
        return

    for m, sent in zip(unprocessed, result):
        db.mark_processed(m.id, sent.id, status="ok")
        db.increment_stat(db.STAT_COPIED)


# ── Public entry points ───────────────────────────────────────────────────────

async def migrate(client: TelegramClient) -> None:
    """
    Main migration loop. Walks source channel oldest → newest,
    forwarding each message (or album group) without source attribution.
    Automatically resumes from the last processed message.
    """
    source = await client.get_entity(_resolve_channel(SOURCE_CHANNEL))
    dest   = await client.get_entity(_resolve_channel(DEST_CHANNEL))

    log.info("Source  : %s  (%s)", SOURCE_CHANNEL, getattr(source, 'title', ''))
    log.info("Dest    : %s  (%s)", DEST_CHANNEL,   getattr(dest,   'title', ''))
    log.info("DRY_RUN : %s", DRY_RUN)
    log.info("LIMIT   : %s", LIMIT or "none")
    log.info("Mode    : forward (hide_author=True, no download)")

    # ── Resume logic ─────────────────────────────────────────────────────────
    resume_after_id: Optional[int] = None
    if START_FROM_MESSAGE_ID:
        resume_after_id = START_FROM_MESSAGE_ID - 1
        log.info("[RESUME] Starting from message id >= %d", START_FROM_MESSAGE_ID)
    else:
        last = db.get_last_processed_id()
        if last:
            resume_after_id = last
            log.info("[RESUME] Resuming after last processed id=%d", last)

    iter_kwargs: dict = {
        "entity": source,
        "reverse": True,
        "limit": LIMIT if LIMIT else None,
    }
    if resume_after_id:
        iter_kwargs["min_id"] = resume_after_id

    # ── Iteration ─────────────────────────────────────────────────────────────
    total_seen = 0
    album_buffer: dict[int, list[Message]] = {}

    async def flush_album(grouped_id: int) -> None:
        msgs = album_buffer.pop(grouped_id, [])
        if msgs:
            await _process_album(client, source, dest, msgs)
            await asyncio.sleep(DELAY_BETWEEN_UPLOADS)

    async for msg in client.iter_messages(**iter_kwargs):
        total_seen += 1

        if END_AT_MESSAGE_ID and msg.id > END_AT_MESSAGE_ID:
            log.info("[SCAN] Reached END_AT_MESSAGE_ID=%d, stopping.", END_AT_MESSAGE_ID)
            break

        if msg.grouped_id:
            gid = msg.grouped_id
            album_buffer.setdefault(gid, [])
            album_buffer[gid].append(msg)
            continue

        # Flush any buffered album before processing a non-album message
        for gid in list(album_buffer.keys()):
            await flush_album(gid)

        await _process_message(client, source, dest, msg)
        await asyncio.sleep(DELAY_BETWEEN_UPLOADS)

    # Flush remaining albums
    for gid in list(album_buffer.keys()):
        await flush_album(gid)

    log.info("Migration complete. Total messages seen: %d", total_seen)
    _print_stats()


async def retry_failed(client: TelegramClient) -> None:
    """Re-forward all messages recorded in the failures table."""
    failed_ids = db.get_failed_ids()
    if not failed_ids:
        log.info("No failed messages to retry.")
        return

    source = await client.get_entity(_resolve_channel(SOURCE_CHANNEL))
    dest   = await client.get_entity(_resolve_channel(DEST_CHANNEL))

    log.info("[RETRY] %d failed messages to retry", len(failed_ids))
    for src_id in failed_ids:
        db.remove_failure(src_id)
        result = await _forward(client, source, dest, [src_id])
        if result:
            db.mark_processed(src_id, result[0].id, status="ok")
            db.increment_stat(db.STAT_COPIED)
            log.info("[RETRY] msg_id=%d OK", src_id)
        else:
            db.record_failure(src_id, "Retry forward failed")
            db.mark_processed(src_id, None, status="failed")
            db.increment_stat(db.STAT_FAILED)
            log.error("[RETRY] msg_id=%d still failing", src_id)
        await asyncio.sleep(DELAY_BETWEEN_UPLOADS)

    log.info("[RETRY] Done.")
    _print_stats()


async def test_single_message(client: TelegramClient, msg_id: int) -> None:
    """Forward a single message for testing purposes."""
    source = await client.get_entity(_resolve_channel(SOURCE_CHANNEL))
    dest   = await client.get_entity(_resolve_channel(DEST_CHANNEL))

    msgs = await client.get_messages(source, ids=msg_id)
    msg = msgs[0] if isinstance(msgs, list) else msgs
    if msg is None:
        log.error("Message %d not found in source channel", msg_id)
        return

    log.info("[TEST] Forwarding single message id=%d", msg_id)
    await _process_message(client, source, dest, msg)


def _print_stats() -> None:
    stats = db.get_all_stats()
    log.info("── Migration Stats ─────────────────")
    log.info("  Scanned  : %d", stats.get(db.STAT_SCANNED, 0))
    log.info("  Forwarded: %d", stats.get(db.STAT_COPIED,  0))
    log.info("  Skipped  : %d", stats.get(db.STAT_SKIPPED, 0))
    log.info("  Failed   : %d", stats.get(db.STAT_FAILED,  0))
    log.info("────────────────────────────────────")
