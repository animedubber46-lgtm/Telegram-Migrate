"""
Step 2: Sign in using the code from Telegram and the saved phone_code_hash.
Usage: python3 login_step2_signin.py <code>
"""
import asyncio, sys, os, json
sys.path.insert(0, os.path.dirname(__file__))
from dotenv import load_dotenv
load_dotenv()

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
PHONE = os.environ["PHONE"]
HASH_FILE = os.path.join(os.path.dirname(__file__), ".phone_hash")

async def signin(code: str):
    if not os.path.exists(HASH_FILE):
        print("ERROR: Run login_step1_request.py first.")
        sys.exit(1)

    with open(HASH_FILE) as f:
        data = json.load(f)
    phone_code_hash = data["hash"]

    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.connect()

    try:
        await client.sign_in(phone=PHONE, code=code, phone_code_hash=phone_code_hash)
    except SessionPasswordNeededError:
        pw = input("2FA password: ").strip()
        await client.sign_in(password=pw)

    session_string = client.session.save()

    # Write session to .env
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

    os.remove(HASH_FILE)
    print("\nLogin successful! Session saved to .env")
    me = await client.get_me()
    print(f"Logged in as: {me.first_name} (@{me.username})")
    await client.disconnect()

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 login_step2_signin.py <code>")
        sys.exit(1)
    asyncio.run(signin(sys.argv[1].strip()))
