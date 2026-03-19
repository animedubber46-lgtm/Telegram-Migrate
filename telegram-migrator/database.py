"""
database.py - SQLite persistence for migration state.

Tables
------
processed_messages  – one row per successfully copied message
failures            – messages that failed after all retries
stats               – key/value store for aggregate counters
"""

import sqlite3
from datetime import datetime
from typing import Optional

from config import DB_PATH
from logger import log


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")   # better write concurrency
    conn.execute("PRAGMA synchronous=NORMAL") # balance safety / speed
    return conn


def init_db() -> None:
    """Create tables if they do not exist yet."""
    conn = _connect()
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS processed_messages (
                source_msg_id   INTEGER PRIMARY KEY,
                dest_msg_id     INTEGER,
                status          TEXT NOT NULL DEFAULT 'ok',
                error           TEXT,
                file_path       TEXT,
                created_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS failures (
                source_msg_id   INTEGER PRIMARY KEY,
                reason          TEXT,
                retry_count     INTEGER DEFAULT 0,
                updated_at      TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stats (
                key     TEXT PRIMARY KEY,
                value   TEXT NOT NULL DEFAULT '0'
            );
        """)
        conn.commit()
        log.debug("Database initialised at %s", DB_PATH)
    finally:
        conn.close()


# ── Processed messages ────────────────────────────────────────────────────────

def is_processed(source_msg_id: int) -> bool:
    """Return True if this source message id is already in processed_messages."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT 1 FROM processed_messages WHERE source_msg_id = ?",
            (source_msg_id,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def mark_processed(
    source_msg_id: int,
    dest_msg_id: Optional[int],
    status: str = "ok",
    error: Optional[str] = None,
    file_path: Optional[str] = None,
) -> None:
    """Insert or replace a processed_messages row."""
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO processed_messages
                (source_msg_id, dest_msg_id, status, error, file_path, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                source_msg_id,
                dest_msg_id,
                status,
                error,
                file_path,
                datetime.utcnow().isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_last_processed_id() -> Optional[int]:
    """Return the highest source_msg_id that was successfully processed."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT MAX(source_msg_id) AS m FROM processed_messages WHERE status = 'ok'"
        ).fetchone()
        return row["m"] if row and row["m"] is not None else None
    finally:
        conn.close()


# ── Failures ──────────────────────────────────────────────────────────────────

def record_failure(source_msg_id: int, reason: str, retry_count: int = 0) -> None:
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO failures
                (source_msg_id, reason, retry_count, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (source_msg_id, reason, retry_count, datetime.utcnow().isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def get_failed_ids() -> list[int]:
    """Return all source_msg_ids that are in the failures table."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT source_msg_id FROM failures ORDER BY source_msg_id"
        ).fetchall()
        return [r["source_msg_id"] for r in rows]
    finally:
        conn.close()


def remove_failure(source_msg_id: int) -> None:
    conn = _connect()
    try:
        conn.execute(
            "DELETE FROM failures WHERE source_msg_id = ?", (source_msg_id,)
        )
        conn.commit()
    finally:
        conn.close()


# ── Stats ─────────────────────────────────────────────────────────────────────

STAT_SCANNED = "total_scanned"
STAT_COPIED = "total_copied"
STAT_SKIPPED = "total_skipped"
STAT_FAILED = "total_failed"
STAT_BYTES = "total_bytes"


def _ensure_stat(conn: sqlite3.Connection, key: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO stats (key, value) VALUES (?, '0')", (key,)
    )


def increment_stat(key: str, amount: int = 1) -> None:
    conn = _connect()
    try:
        _ensure_stat(conn, key)
        conn.execute(
            "UPDATE stats SET value = CAST(CAST(value AS INTEGER) + ? AS TEXT) WHERE key = ?",
            (amount, key),
        )
        conn.commit()
    finally:
        conn.close()


def get_stat(key: str) -> int:
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT value FROM stats WHERE key = ?", (key,)
        ).fetchone()
        return int(row["value"]) if row else 0
    finally:
        conn.close()


def get_all_stats() -> dict[str, int]:
    conn = _connect()
    try:
        rows = conn.execute("SELECT key, value FROM stats").fetchall()
        return {r["key"]: int(r["value"]) for r in rows}
    finally:
        conn.close()


def reset_stats() -> None:
    conn = _connect()
    try:
        conn.execute("DELETE FROM stats")
        conn.commit()
    finally:
        conn.close()
