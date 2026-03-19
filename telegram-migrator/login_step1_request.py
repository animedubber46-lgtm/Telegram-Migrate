"""
Step 1: Send the login code request to Telegram and save the phone_code_hash.
Run this ONCE, then immediately provide the code for step 2.
"""
import asyncio, sys, os, json
sys.path.insert(0, os.path.dirname(__file__))
from dotenv import load_dotenv
load_dotenv()

from telethon import TelegramClient
from telethon.sessions import StringSession

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
PHONE = os.environ["PHONE"]
HASH_FILE = os.path.join(os.path.dirname(__file__), ".phone_hash")

async def request_code():
    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.connect()
    sent = await client.send_code_request(PHONE)
    # Save hash for step 2
    with open(HASH_FILE, "w") as f:
        json.dump({"hash": sent.phone_code_hash}, f)
    print(f"Code sent to {PHONE}. Now run step 2 with the code.")
    await client.disconnect()

asyncio.run(request_code())
