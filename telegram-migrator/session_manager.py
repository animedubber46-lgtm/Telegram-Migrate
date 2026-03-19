"""
session_manager.py - Telethon session helpers.

Supports:
  • String Session (preferred for VPS headless use)
  • Phone-number login (interactive – for first-run or session generation)
"""

import asyncio
from telethon import TelegramClient
from telethon.sessions import StringSession

from config import API_ID, API_HASH, STRING_SESSION, PHONE, validate_config
from logger import log


def _make_client() -> TelegramClient:
    """Create a TelegramClient using StringSession if available, else file session."""
    if STRING_SESSION:
        session = StringSession(STRING_SESSION)
        log.debug("Using String Session")
    else:
        session = "migration_session"
        log.debug("Using file session: migration_session.session")

    return TelegramClient(session, API_ID, API_HASH)


async def get_authenticated_client() -> TelegramClient:
    """
    Return a started, authenticated TelegramClient.

    When STRING_SESSION is set we connect directly — no interactive prompt needed.
    Without a session, client.start() will handle interactive phone/OTP login.
    """
    client = _make_client()

    if STRING_SESSION:
        # Session already contains auth — just connect and verify
        await client.connect()
    else:
        # Interactive login (will prompt for phone/OTP if not already authorised)
        await client.start(phone=PHONE if PHONE else None)

    if not await client.is_user_authorized():
        raise RuntimeError(
            "Client is not authorised. "
            "Run login_interactive.py to create a String Session first."
        )

    me = await client.get_me()
    log.info("Logged in as: %s (id=%s)", me.username or me.first_name, me.id)
    return client


async def generate_and_print_session() -> None:
    """
    Interactive helper: logs in, prints the String Session, then disconnects.
    Run once on a machine with a terminal; copy the printed session to .env.
    """
    if not API_ID or not API_HASH:
        raise EnvironmentError("API_ID and API_HASH must be set in .env")

    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.start(phone=PHONE if PHONE else None)

    session_string = client.session.save()
    print("\n" + "=" * 60)
    print("Copy the following line into your .env as STRING_SESSION=")
    print("=" * 60)
    print(session_string)
    print("=" * 60 + "\n")

    await client.disconnect()
