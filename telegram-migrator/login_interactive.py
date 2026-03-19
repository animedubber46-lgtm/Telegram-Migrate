"""
login_interactive.py - Single-process interactive login.
Sends the code request and immediately waits for you to type the code.
Type the code directly in this console — do NOT paste it elsewhere.
"""
import asyncio, sys, os
sys.path.insert(0, os.path.dirname(__file__))
from dotenv import load_dotenv
load_dotenv()

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError

API_ID  = int(os.environ["API_ID"])
API_HASH     = os.environ["API_HASH"]
PHONE        = os.environ["PHONE"]

async def main():
    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.connect()

    print(f"\nSending login code to {PHONE} ...")
    sent = await client.send_code_request(PHONE)
    print("Code sent! Check your Telegram app or SMS.\n")

    code = input(">>> Enter the code here and press Enter: ").strip()

    try:
        await client.sign_in(phone=PHONE, code=code, phone_code_hash=sent.phone_code_hash)
    except SessionPasswordNeededError:
        pw = input(">>> 2FA password required. Enter it here: ").strip()
        await client.sign_in(password=pw)

    me = await client.get_me()
    print(f"\nLogged in as: {me.first_name} (@{me.username})")

    session_string = client.session.save()

    # Save session to .env automatically
    env_path = os.path.join(os.path.dirname(__file__), ".env")
    lines = open(env_path).readlines()
    with open(env_path, "w") as f:
        for line in lines:
            if line.startswith("STRING_SESSION="):
                f.write(f"STRING_SESSION={session_string}\n")
            elif line.startswith("PHONE="):
                f.write("PHONE=\n")
            else:
                f.write(line)

    print("\nSession saved to .env — you are ready to migrate!")
    await client.disconnect()

asyncio.run(main())
