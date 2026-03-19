"""
login_direct.py - Non-interactive login: pass the OTP code as a command-line argument.
Usage: python3 login_direct.py <otp_code>

Sends the code request and signs in immediately, then prints the String Session.
"""
import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from dotenv import load_dotenv
load_dotenv()

from telethon import TelegramClient
from telethon.sessions import StringSession

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
PHONE = os.environ["PHONE"]


async def login(code: str):
    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.connect()

    print(f"Sending code request to {PHONE} ...")
    sent = await client.send_code_request(PHONE)

    print(f"Signing in with code: {code}")
    try:
        await client.sign_in(phone=PHONE, code=code, phone_code_hash=sent.phone_code_hash)
    except Exception as e:
        if "2FA" in str(e) or "password" in str(e).lower() or "SessionPasswordNeededError" in type(e).__name__:
            password = input("2FA password required: ").strip()
            await client.sign_in(password=password)
        else:
            raise

    session_string = client.session.save()
    print("\n" + "=" * 60)
    print("SUCCESS! Copy this into your .env as STRING_SESSION=")
    print("=" * 60)
    print(session_string)
    print("=" * 60 + "\n")

    # Auto-write to .env
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    lines = open(env_path).readlines()
    with open(env_path, "w") as f:
        for line in lines:
            if line.startswith("STRING_SESSION="):
                f.write(f"STRING_SESSION={session_string}\n")
            elif line.startswith("PHONE="):
                f.write("PHONE=\n")  # clear phone after session saved
            else:
                f.write(line)
    print(f"Session also auto-saved to {env_path}")

    await client.disconnect()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 login_direct.py <otp_code>")
        sys.exit(1)
    code = sys.argv[1].strip()
    asyncio.run(login(code))
