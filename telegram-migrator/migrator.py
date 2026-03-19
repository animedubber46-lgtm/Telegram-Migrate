"""
migrator.py - Core migration engine.

Reads messages from SOURCE_CHANNEL (oldest first), downloads media,
re-uploads to DEST_CHANNEL as fresh posts, and tracks progress in SQLite.

Key design decisions
--------------------
• Uses iter_messages(reverse=True) so we always walk oldest → newest.
• Album (grouped) messages are collected and sent as a single media group.
• FloodWaitError is caught globally and sleeps exactly the required seconds.
• Temp files are deleted immediately after a successful upload.
• Chunked processing: we never hold the full message list in memory.
"""

import asyncio
import os
import time
from pathlib import Path
from typing import Optional

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.tl.types import (
    Message,
    MessageMediaPhoto,
    MessageMediaDocument,
    InputMediaUploadedPhoto,
    InputMediaUploadedDocument,
)

import database as db
from caption_cleaner import clean_caption
from config import (
    SOURCE_CHANNEL,
    DEST_CHANNEL,
    KEEP_CAPTION,
    COPY_TEXT_MESSAGES,
    DRY_RUN,
    LIMIT,
    START_FROM_MESSAGE_ID,
    END_AT_MESSAGE_ID,
    DELAY_BETWEEN_UPLOADS,
    MAX_RETRIES,
    TEMP_DIR,
)
from logger import log

# Maximum messages to fetch per Telethon page (Telegram API limit is 100)
BATCH_SIZE = 100


def _resolve_channel(ch: str):
    """Convert numeric channel string to int; leave usernames/links as str."""
    try:
        return int(ch)
    except ValueError:
        return ch


def _has_media(msg: Message) -> bool:
    """Return True if the message carries downloadable media."""
    return msg.media is not None and not isinstance(msg.media, type(None))


def _get_temp_path(msg_id: int, extension: str = "") -> Path:
    """Build a deterministic temp file path for a given message id."""
    tmp = Path(TEMP_DIR)
    tmp.mkdir(parents=True, exist_ok=True)
    return tmp / f"msg_{msg_id}{extension}"


def _caption_for(msg: Message) -> Optional[str]:
    """Return the caption to send, respecting KEEP_CAPTION and cleaning rules."""
    if not KEEP_CAPTION:
        return None
    raw = msg.text or ""
    return clean_caption(raw) or None


async def _sleep_floodwait(seconds: int) -> None:
    log.warning("[FLOODWAIT] Sleeping %d seconds as requested by Telegram.", seconds)
    await asyncio.sleep(seconds + 1)  # +1 safety buffer


async def _download_media(client: TelegramClient, msg: Message) -> Optional[Path]:
    """
    Download msg's media to TEMP_DIR.
    Returns the path on success, None on failure.
    """
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            path = await client.download_media(msg, file=str(TEMP_DIR) + "/")
            if path:
                log.debug("[DOWNLOAD] msg_id=%d -> %s (attempt %d)", msg.id, path, attempt)
                return Path(path)
            log.warning("[DOWNLOAD] msg_id=%d returned no path (attempt %d)", msg.id, attempt)
        except FloodWaitError as e:
            await _sleep_floodwait(e.seconds)
        except Exception as exc:
            log.error("[DOWNLOAD] msg_id=%d attempt %d failed: %s", msg.id, attempt, exc)
            await asyncio.sleep(2 ** attempt)
    return None


async def _upload_single(
    client: TelegramClient,
    dest,
    msg: Message,
    file_path: Path,
) -> Optional[Message]:
    """Upload a single-media message. Returns the sent Message or None."""
    caption = _caption_for(msg)

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            sent = await client.send_file(
                dest,
                file=str(file_path),
                caption=caption,
                supports_streaming=True,
                force_document=False,
            )
            log.info(
                "[UPLOAD] src=%d -> dest=%d (%s) attempt=%d",
                msg.id,
                sent.id,
                file_path.name,
                attempt,
            )
            return sent
        except FloodWaitError as e:
            await _sleep_floodwait(e.seconds)
        except Exception as exc:
            log.error(
                "[UPLOAD] src=%d attempt=%d failed: %s", msg.id, attempt, exc
            )
            await asyncio.sleep(2 ** attempt)
    return None


async def _upload_album(
    client: TelegramClient,
    dest,
    messages: list[Message],
    file_paths: list[Path],
) -> Optional[list[Message]]:
    """
    Upload an album (grouped media) as a single send_file call with multiple files.
    Returns list of sent Messages or None on complete failure.
    """
    caption = _caption_for(messages[0])

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            sent = await client.send_file(
                dest,
                file=[str(p) for p in file_paths],
                caption=caption,
                supports_streaming=True,
            )
            ids = [s.id for s in (sent if isinstance(sent, list) else [sent])]
            log.info(
                "[UPLOAD] album src=%s -> dest=%s attempt=%d",
                [m.id for m in messages],
                ids,
                attempt,
            )
            return sent if isinstance(sent, list) else [sent]
        except FloodWaitError as e:
            await _sleep_floodwait(e.seconds)
        except Exception as exc:
            log.error(
                "[UPLOAD] album src=%s attempt=%d failed: %s",
                [m.id for m in messages],
                attempt,
                exc,
            )
            await asyncio.sleep(2 ** attempt)
    return None


def _cleanup(paths: list[Path]) -> None:
    """Delete temp files after a successful upload."""
    for p in paths:
        try:
            if p and p.exists():
                p.unlink()
                log.debug("[CLEANUP] Deleted temp file: %s", p)
        except OSError as exc:
            log.warning("[CLEANUP] Could not delete %s: %s", p, exc)


async def _process_single_message(
    client: TelegramClient, dest, msg: Message
) -> None:
    """Handle one non-album message."""
    src_id = msg.id

    # ── Skip checks ─────────────────────────────────────────────────────────
    if db.is_processed(src_id):
        log.info("[SKIP] msg_id=%d already processed", src_id)
        db.increment_stat(db.STAT_SKIPPED)
        return

    has_media = _has_media(msg)

    if not has_media:
        if not COPY_TEXT_MESSAGES:
            log.info("[SKIP] msg_id=%d no media, COPY_TEXT_MESSAGES=false", src_id)
            db.increment_stat(db.STAT_SKIPPED)
            db.mark_processed(src_id, None, status="skipped")
            return
        # Text-only message
        if DRY_RUN:
            log.info("[DRY_RUN] Would send text msg_id=%d", src_id)
            db.mark_processed(src_id, None, status="dry_run")
            db.increment_stat(db.STAT_COPIED)
            return
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                caption = _caption_for(msg)
                sent = await client.send_message(dest, caption or "")
                db.mark_processed(src_id, sent.id, status="ok")
                db.increment_stat(db.STAT_COPIED)
                return
            except FloodWaitError as e:
                await _sleep_floodwait(e.seconds)
            except Exception as exc:
                log.error("[UPLOAD] text msg_id=%d attempt %d: %s", src_id, attempt, exc)
                await asyncio.sleep(2 ** attempt)
        db.record_failure(src_id, "Text message upload failed after retries")
        db.mark_processed(src_id, None, status="failed")
        db.increment_stat(db.STAT_FAILED)
        return

    # ── Media message ────────────────────────────────────────────────────────
    log.info("[SCAN] msg_id=%d has media", src_id)
    db.increment_stat(db.STAT_SCANNED)

    if DRY_RUN:
        log.info("[DRY_RUN] Would download+upload msg_id=%d", src_id)
        db.mark_processed(src_id, None, status="dry_run")
        db.increment_stat(db.STAT_COPIED)
        return

    file_path = await _download_media(client, msg)
    if file_path is None:
        log.error("[FAILED] msg_id=%d download failed after retries", src_id)
        db.record_failure(src_id, "Download failed after retries")
        db.mark_processed(src_id, None, status="failed")
        db.increment_stat(db.STAT_FAILED)
        return

    file_size = file_path.stat().st_size if file_path.exists() else 0
    db.increment_stat(db.STAT_BYTES, file_size)

    sent = await _upload_single(client, dest, msg, file_path)
    _cleanup([file_path])

    if sent is None:
        log.error("[FAILED] msg_id=%d upload failed after retries", src_id)
        db.record_failure(src_id, "Upload failed after retries")
        db.mark_processed(src_id, None, status="failed")
        db.increment_stat(db.STAT_FAILED)
        return

    db.mark_processed(src_id, sent.id, status="ok", file_path=str(file_path))
    db.increment_stat(db.STAT_COPIED)


async def _process_album(
    client: TelegramClient, dest, messages: list[Message]
) -> None:
    """Handle a group of messages that share a grouped_id (album)."""
    # Skip entire album if all already processed
    unprocessed = [m for m in messages if not db.is_processed(m.id)]
    if not unprocessed:
        log.info("[SKIP] album already processed: %s", [m.id for m in messages])
        db.increment_stat(db.STAT_SKIPPED, len(messages))
        return

    log.info("[SCAN] album: %s", [m.id for m in messages])
    db.increment_stat(db.STAT_SCANNED, len(messages))

    if DRY_RUN:
        for m in messages:
            log.info("[DRY_RUN] Would upload album part msg_id=%d", m.id)
            db.mark_processed(m.id, None, status="dry_run")
            db.increment_stat(db.STAT_COPIED)
        return

    # Download all parts
    file_paths: list[Path] = []
    for msg in messages:
        p = await _download_media(client, msg)
        if p is None:
            # Partial download failure – fall back to individual uploads
            log.warning(
                "[DOWNLOAD] Album part msg_id=%d failed; sending as individual", msg.id
            )
            await _process_single_message(client, dest, msg)
            _cleanup(file_paths)
            return
        file_paths.append(p)

    total_bytes = sum(p.stat().st_size for p in file_paths if p.exists())
    db.increment_stat(db.STAT_BYTES, total_bytes)

    sent_list = await _upload_album(client, dest, messages, file_paths)
    _cleanup(file_paths)

    if sent_list is None:
        for msg in messages:
            log.error("[FAILED] album msg_id=%d upload failed", msg.id)
            db.record_failure(msg.id, "Album upload failed after retries")
            db.mark_processed(msg.id, None, status="failed")
            db.increment_stat(db.STAT_FAILED)
        return

    for msg, sent in zip(messages, sent_list):
        db.mark_processed(msg.id, sent.id, status="ok")
        db.increment_stat(db.STAT_COPIED)


# ── Public entry points ───────────────────────────────────────────────────────

async def migrate(client: TelegramClient) -> None:
    """
    Main migration loop. Walks source channel oldest→newest, processing each
    message (or album group) and tracking state in SQLite.
    """
    source = await client.get_entity(_resolve_channel(SOURCE_CHANNEL))
    dest = await client.get_entity(_resolve_channel(DEST_CHANNEL))

    log.info("Source  : %s", SOURCE_CHANNEL)
    log.info("Dest    : %s", DEST_CHANNEL)
    log.info("DRY_RUN : %s", DRY_RUN)
    log.info("LIMIT   : %s", LIMIT or "none")

    # Determine where to resume
    resume_after_id: Optional[int] = None
    if START_FROM_MESSAGE_ID:
        resume_after_id = START_FROM_MESSAGE_ID - 1
        log.info("[RESUME] Starting from message id >= %d", START_FROM_MESSAGE_ID)
    else:
        last = db.get_last_processed_id()
        if last:
            resume_after_id = last
            log.info("[RESUME] Resuming after last processed id=%d", last)

    # Telethon's min_id is exclusive, offset_id also exclusive
    iter_kwargs: dict = {
        "entity": source,
        "reverse": True,  # oldest first
        "limit": LIMIT if LIMIT else None,
    }
    if resume_after_id:
        iter_kwargs["min_id"] = resume_after_id  # exclusive lower bound

    total_seen = 0
    album_buffer: dict[int, list[Message]] = {}  # grouped_id -> [messages]

    async def flush_album(grouped_id: int) -> None:
        """Process a completed album buffer."""
        msgs = album_buffer.pop(grouped_id, [])
        if msgs:
            await _process_album(client, dest, msgs)
            await asyncio.sleep(DELAY_BETWEEN_UPLOADS)

    async for msg in client.iter_messages(**iter_kwargs):
        total_seen += 1

        # Enforce END_AT_MESSAGE_ID
        if END_AT_MESSAGE_ID and msg.id > END_AT_MESSAGE_ID:
            log.info("[SCAN] Reached END_AT_MESSAGE_ID=%d, stopping.", END_AT_MESSAGE_ID)
            break

        # Album (grouped) handling
        if msg.grouped_id:
            gid = msg.grouped_id
            album_buffer.setdefault(gid, [])
            album_buffer[gid].append(msg)
            # Peek-ahead: we can't know if more parts are coming,
            # but Telegram groups consecutive messages → flush when group changes.
            # We flush after the NEXT message arrives with a different group_id.
            # Handled below via deferred flush.
            continue  # accumulate, don't process yet

        # Flush any pending album before handling a non-album message
        for gid in list(album_buffer.keys()):
            await flush_album(gid)

        # Normal single message
        await _process_single_message(client, dest, msg)
        await asyncio.sleep(DELAY_BETWEEN_UPLOADS)

    # Flush any remaining albums at end of iteration
    for gid in list(album_buffer.keys()):
        await flush_album(gid)

    log.info("Migration complete. Total messages seen: %d", total_seen)
    _print_stats()


async def retry_failed(client: TelegramClient) -> None:
    """Re-attempt all messages listed in the failures table."""
    failed_ids = db.get_failed_ids()
    if not failed_ids:
        log.info("No failed messages to retry.")
        return

    source = await client.get_entity(_resolve_channel(SOURCE_CHANNEL))
    dest = await client.get_entity(_resolve_channel(DEST_CHANNEL))

    log.info("[RETRY] %d failed messages to retry", len(failed_ids))
    for src_id in failed_ids:
        msgs = await client.get_messages(source, ids=src_id)
        if not msgs:
            log.warning("[RETRY] Source message %d not found", src_id)
            continue
        msg = msgs[0] if isinstance(msgs, list) else msgs
        # Remove from failures so we get a fresh attempt
        db.remove_failure(src_id)
        await _process_single_message(client, dest, msg)
        await asyncio.sleep(DELAY_BETWEEN_UPLOADS)

    log.info("[RETRY] Done.")
    _print_stats()


async def test_single_message(client: TelegramClient, msg_id: int) -> None:
    """Download + upload a single message for testing purposes."""
    source = await client.get_entity(_resolve_channel(SOURCE_CHANNEL))
    dest = await client.get_entity(_resolve_channel(DEST_CHANNEL))

    msgs = await client.get_messages(source, ids=msg_id)
    msg = msgs[0] if isinstance(msgs, list) else msgs
    if msg is None:
        log.error("Message %d not found in source channel", msg_id)
        return

    log.info("[TEST] Processing single message id=%d", msg_id)
    await _process_single_message(client, dest, msg)


def _print_stats() -> None:
    stats = db.get_all_stats()
    log.info("── Migration Stats ─────────────────")
    log.info("  Scanned : %d", stats.get(db.STAT_SCANNED, 0))
    log.info("  Copied  : %d", stats.get(db.STAT_COPIED, 0))
    log.info("  Skipped : %d", stats.get(db.STAT_SKIPPED, 0))
    log.info("  Failed  : %d", stats.get(db.STAT_FAILED, 0))
    bytes_total = stats.get(db.STAT_BYTES, 0)
    log.info("  Bytes   : %.2f MB", bytes_total / (1024 * 1024))
    log.info("────────────────────────────────────")
