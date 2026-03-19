"""
command_handler.py - Live command listener for /addtask and /upload.

Registers Telethon event handlers on the shared client so the userbot
responds to commands in ANY chat (DM, channel, group, saved messages).

Commands
--------
  /addtask <t.me_link>
      Download media from the bot link with live progress.
      The file is kept in a per-user task queue.
      After download, reply tells you to use /upload.

  /upload <destination> [t.me_link]
      • With a link  → full pipeline (fetch + download + upload) to <destination>.
      • Without link → upload the last /addtask file to <destination>.
      Live progress is shown in the chat where you typed the command.

  /tasks
      List your queued (downloaded but not yet uploaded) files.

  /cleartasks
      Remove all queued files for your user.
"""

import asyncio
import os
import re
import time
from pathlib import Path
from typing import Optional

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError
from telethon.tl.types import (
    DocumentAttributeFilename,
    DocumentAttributeVideo,
    DocumentAttributeAudio,
    MessageMediaPhoto,
    MessageMediaDocument,
)

from bot_fetcher import parse_bot_link, _resolve_destination, _wait_for_bot_reply
from caption_cleaner import clean_caption
from config import TEMP_DIR, MAX_RETRIES, DELAY_BETWEEN_UPLOADS
from logger import log

# ── Task queue ────────────────────────────────────────────────────────────────
# { sender_id: [{"path": str, "name": str, "size": int, "caption": str}, ...] }
_task_queue: dict[int, list[dict]] = {}

# Progress update throttle (seconds)
_PROGRESS_THROTTLE = 2.0


# ── Caption generation ────────────────────────────────────────────────────────

_VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts"}
_AUDIO_EXTS = {".mp3", ".flac", ".aac", ".ogg", ".opus", ".wav", ".m4a"}
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff"}
_DOC_EXTS   = {".pdf", ".zip", ".rar", ".7z", ".tar", ".gz", ".epub", ".docx", ".xlsx"}


def _human_size(n_bytes: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n_bytes < 1024:
            return f"{n_bytes:.1f} {unit}"
        n_bytes /= 1024
    return f"{n_bytes:.1f} TB"


def _media_type_label(ext: str) -> str:
    ext = ext.lower()
    if ext in _VIDEO_EXTS:
        return "Video"
    if ext in _AUDIO_EXTS:
        return "Audio"
    if ext in _IMAGE_EXTS:
        return "Photo"
    if ext in _DOC_EXTS:
        return "Document"
    return "File"


def generate_caption(file_path: str, original_caption: str = "") -> str:
    """
    Build a clean caption for an uploaded file.

    Priority:
      1. Use the original caption (stripped of links/mentions) if non-empty.
      2. Fall back to a caption derived from the filename + size.
    """
    path = Path(file_path)
    size_str = _human_size(path.stat().st_size) if path.exists() else ""
    ext = path.suffix.lower()
    label = _media_type_label(ext)
    stem = path.stem

    cleaned = clean_caption(original_caption)
    if cleaned:
        if size_str:
            return f"{cleaned}\n\n📦 {size_str}"
        return cleaned

    # Auto-generate from filename
    name_clean = re.sub(r"[._\-]+", " ", stem).strip()
    parts = [f"🎬 {name_clean}" if label == "Video"
             else f"🖼 {name_clean}" if label == "Photo"
             else f"🎵 {name_clean}" if label == "Audio"
             else f"📄 {name_clean}"]
    if size_str:
        parts.append(f"📦 {size_str}")
    return "\n".join(parts)


# ── Progress helpers ──────────────────────────────────────────────────────────

def _make_progress_bar(current: int, total: int, width: int = 16) -> str:
    if total <= 0:
        return "░" * width
    filled = int(width * current / total)
    return "█" * filled + "░" * (width - filled)


def _progress_text(label: str, current: int, total: int) -> str:
    pct = (current / total * 100) if total > 0 else 0
    bar = _make_progress_bar(current, total)
    cur_str = _human_size(current)
    tot_str = _human_size(total) if total > 0 else "?"
    return (
        f"{label}\n"
        f"[{bar}] {pct:.1f}%\n"
        f"{cur_str} / {tot_str}"
    )


class _ProgressReporter:
    """Edits a Telegram message with throttled progress updates."""

    def __init__(self, message, label: str):
        self._msg = message
        self._label = label
        self._last_edit = 0.0
        self._last_pct = -1

    async def __call__(self, current: int, total: int):
        now = time.monotonic()
        pct = int(current / total * 100) if total > 0 else 0
        if now - self._last_edit < _PROGRESS_THROTTLE and pct != 100:
            return
        if pct == self._last_pct and pct != 100:
            return
        self._last_edit = now
        self._last_pct = pct
        try:
            await self._msg.edit(_progress_text(self._label, current, total))
        except Exception:
            pass


# ── Core fetch-download-upload pipeline ──────────────────────────────────────

async def _fetch_download(
    client: TelegramClient,
    link: str,
    status_msg,
) -> Optional[tuple[str, str]]:
    """
    Trigger a bot with *link*, wait for media, download it.
    Returns (local_file_path, original_caption) or None on failure.
    Edits *status_msg* with live progress.
    """
    try:
        bot_username, start_param = parse_bot_link(link)
    except ValueError as exc:
        await status_msg.edit(f"❌ Invalid link: {exc}")
        return None

    await status_msg.edit(f"🔍 Contacting @{bot_username} …")

    try:
        bot = await client.get_entity(bot_username)
    except Exception as exc:
        await status_msg.edit(f"❌ Cannot find bot @{bot_username}: {exc}")
        return None

    existing = await client.get_messages(bot, limit=1)
    last_id = existing[0].id if existing else 0

    cmd = f"/start {start_param}" if start_param else "/start"
    try:
        await client.send_message(bot, cmd)
    except FloodWaitError as e:
        await status_msg.edit(f"⏳ Flood wait {e.seconds}s …")
        await asyncio.sleep(e.seconds + 1)
        await client.send_message(bot, cmd)
    except Exception as exc:
        await status_msg.edit(f"❌ Failed to contact bot: {exc}")
        return None

    await status_msg.edit(f"⏳ Waiting for @{bot_username} to send the file …")
    reply = await _wait_for_bot_reply(client, bot, last_id)

    if reply is None:
        await status_msg.edit("❌ Bot did not send any file within 60 seconds.")
        return None

    original_caption = reply.message or ""

    tmp = Path(TEMP_DIR)
    tmp.mkdir(parents=True, exist_ok=True)

    await status_msg.edit("📥 Downloading …\n[░░░░░░░░░░░░░░░░] 0.0%\n0 B / ?")
    reporter = _ProgressReporter(status_msg, "📥 Downloading …")

    file_path: Optional[str] = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            file_path = await client.download_media(
                reply,
                file=str(tmp) + "/",
                progress_callback=reporter,
            )
            if file_path:
                break
        except FloodWaitError as e:
            await status_msg.edit(f"⏳ Flood wait {e.seconds}s, retrying …")
            await asyncio.sleep(e.seconds + 1)
        except Exception as exc:
            log.error("[CMD] Download attempt %d failed: %s", attempt, exc)
            await asyncio.sleep(2 ** attempt)

    if not file_path:
        await status_msg.edit("❌ Download failed after all retries.")
        return None

    size_str = _human_size(Path(file_path).stat().st_size)
    await status_msg.edit(
        f"✅ Download complete!\n"
        f"📄 {Path(file_path).name}\n"
        f"📦 {size_str}"
    )
    return file_path, original_caption


async def _upload_file(
    client: TelegramClient,
    dest_entity,
    file_path: str,
    caption: str,
    status_msg,
) -> bool:
    """Upload *file_path* to *dest_entity* with live progress in *status_msg*."""
    size_str = _human_size(Path(file_path).stat().st_size)
    await status_msg.edit(
        f"📤 Uploading to destination …\n"
        f"[░░░░░░░░░░░░░░░░] 0.0%\n"
        f"0 B / {size_str}"
    )
    reporter = _ProgressReporter(status_msg, "📤 Uploading …")

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            sent = await client.send_file(
                dest_entity,
                file=file_path,
                caption=caption,
                supports_streaming=True,
                force_document=False,
                progress_callback=reporter,
            )
            await status_msg.edit(
                f"✅ Uploaded!\n"
                f"📄 {Path(file_path).name}\n"
                f"📦 {size_str}\n"
                f"🆔 Message ID: {sent.id}"
            )
            return True
        except FloodWaitError as e:
            await status_msg.edit(f"⏳ Flood wait {e.seconds}s, retrying …")
            await asyncio.sleep(e.seconds + 1)
        except Exception as exc:
            log.error("[CMD] Upload attempt %d failed: %s", attempt, exc)
            if attempt == MAX_RETRIES:
                await status_msg.edit(f"❌ Upload failed: {exc}")
                return False
            await asyncio.sleep(2 ** attempt)
    return False


# ── Event handler registration ────────────────────────────────────────────────

def register_handlers(client: TelegramClient) -> None:
    """Register all command handlers on *client*."""

    # ── /addtask <link> ───────────────────────────────────────────────────────
    @client.on(events.NewMessage(pattern=r"^/addtask\s+(\S+)"))
    async def cmd_addtask(event):
        link = event.pattern_match.group(1).strip()
        sender_id = event.sender_id

        status_msg = await event.reply("⏳ Task received, starting …")
        log.info("[CMD] /addtask from %s: %s", sender_id, link)

        result = await _fetch_download(client, link, status_msg)
        if result is None:
            return

        file_path, original_caption = result
        caption = generate_caption(file_path, original_caption)

        # Store in queue
        if sender_id not in _task_queue:
            _task_queue[sender_id] = []
        _task_queue[sender_id].append({
            "path": file_path,
            "name": Path(file_path).name,
            "size": Path(file_path).stat().st_size,
            "caption": caption,
        })

        await status_msg.edit(
            f"✅ Download complete!\n"
            f"📄 {Path(file_path).name}\n"
            f"📦 {_human_size(Path(file_path).stat().st_size)}\n\n"
            f"Now send:\n"
            f"  /upload <destination>\n\n"
            f"<destination> can be a channel ID, @username, or user ID."
        )

    # ── /upload <destination> [link] ─────────────────────────────────────────
    @client.on(events.NewMessage(pattern=r"^/upload\s+(\S+)(?:\s+(\S+))?"))
    async def cmd_upload(event):
        destination = event.pattern_match.group(1).strip()
        link = (event.pattern_match.group(2) or "").strip()
        sender_id = event.sender_id

        status_msg = await event.reply("⏳ Processing upload request …")
        log.info("[CMD] /upload from %s → dest=%s link=%s", sender_id, destination, link or "(queue)")

        # Resolve destination
        try:
            dest_entity = await client.get_entity(_resolve_destination(destination))
        except Exception as exc:
            await status_msg.edit(f"❌ Cannot find destination '{destination}': {exc}")
            return

        # ── Case 1: link provided → full pipeline ─────────────────────────
        if link and (link.startswith("http") or link.startswith("t.me")):
            result = await _fetch_download(client, link, status_msg)
            if result is None:
                return
            file_path, original_caption = result
            caption = generate_caption(file_path, original_caption)
            success = await _upload_file(client, dest_entity, file_path, caption, status_msg)
            if success:
                try:
                    Path(file_path).unlink()
                except OSError:
                    pass
            return

        # ── Case 2: no link → use queued file ────────────────────────────
        queue = _task_queue.get(sender_id)
        if not queue:
            await status_msg.edit(
                "❌ No queued files found.\n"
                "Use /addtask <link> first to download a file."
            )
            return

        task = queue.pop(0)
        if not queue:
            del _task_queue[sender_id]

        file_path = task["path"]
        caption = task["caption"]

        if not Path(file_path).exists():
            await status_msg.edit(
                f"❌ Queued file no longer exists:\n{task['name']}\n"
                "Please use /addtask <link> again."
            )
            return

        success = await _upload_file(client, dest_entity, file_path, caption, status_msg)
        if success:
            try:
                Path(file_path).unlink()
            except OSError:
                pass
        await asyncio.sleep(DELAY_BETWEEN_UPLOADS)

    # ── /tasks ────────────────────────────────────────────────────────────────
    @client.on(events.NewMessage(pattern=r"^/tasks$"))
    async def cmd_tasks(event):
        sender_id = event.sender_id
        queue = _task_queue.get(sender_id, [])
        if not queue:
            await event.reply("📭 No files in queue.\nUse /addtask <link> to download one.")
            return
        lines = [f"📋 Your queued files ({len(queue)}):"]
        for i, t in enumerate(queue, 1):
            lines.append(f"  {i}. {t['name']} ({_human_size(t['size'])})")
        lines.append("\nSend /upload <destination> to upload the next one.")
        await event.reply("\n".join(lines))

    # ── /cleartasks ───────────────────────────────────────────────────────────
    @client.on(events.NewMessage(pattern=r"^/cleartasks$"))
    async def cmd_cleartasks(event):
        sender_id = event.sender_id
        queue = _task_queue.pop(sender_id, [])
        deleted = 0
        for t in queue:
            try:
                Path(t["path"]).unlink()
                deleted += 1
            except OSError:
                pass
        await event.reply(f"🗑 Cleared {deleted} queued file(s).")

    log.info("[CMD] Command handlers registered: /addtask /upload /tasks /cleartasks")
