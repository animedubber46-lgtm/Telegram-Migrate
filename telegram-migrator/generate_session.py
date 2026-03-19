"""
generate_session.py - One-time helper to create a Telethon String Session.

Run interactively on any machine with a terminal:
    python generate_session.py

It will:
  1. Ask for your phone number (or read PHONE from .env)
  2. Send a Telegram login code to your account
  3. Ask for the OTP (and 2FA password if enabled)
  4. Print the String Session to stdout

Copy the printed session string into your .env file as:
    STRING_SESSION=<the long string>

After that, all future runs (including headless VPS runs) can use the string
session without any further interaction.
"""

import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from session_manager import generate_and_print_session


if __name__ == "__main__":
    print()
    print("Telegram String Session Generator")
    print("==================================")
    print("Make sure API_ID, API_HASH, and PHONE are set in .env")
    print()
    asyncio.run(generate_and_print_session())
