# Telegram Channel Migrator

A production-ready Python tool for copying media from one Telegram channel to another **without forwarding** — so posts appear as fresh uploads with no source attribution.

Built for migrating up to 600,000 messages reliably on an Ubuntu VPS.

---

## Features

- Downloads and re-uploads media (photo, video, document, audio, voice, animation/GIF)
- Preserves album/grouped media
- Configurable caption handling with blacklist cleaning
- SQLite-backed resume — survives crashes, restarts, and FloodWaits
- Dry-run mode for safe testing
- Interactive CLI menu
- Detailed logs to file and console
- Handles FloodWait, retries, and temp file cleanup automatically

---

## Setup on Ubuntu VPS

### 1. Install Python 3.11+

```bash
sudo apt update
sudo apt install -y python3.11 python3.11-venv python3-pip
```

### 2. Clone or copy this directory to your server

```bash
scp -r telegram-migrator/ user@your-vps:/home/user/
```

### 3. Create a virtual environment and install dependencies

```bash
cd telegram-migrator
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

> `cryptg` is optional but recommended — it significantly speeds up Telethon's encryption.

---

## Get Telegram API Credentials

1. Go to [https://my.telegram.org](https://my.telegram.org) and log in.
2. Click **API development tools**.
3. Fill in the form and submit. You'll receive:
   - `API_ID` (a number)
   - `API_HASH` (a 32-character hex string)

Keep these secret — treat them like passwords.

---

## Generate a String Session

A String Session lets the tool run headlessly on your VPS without interactive login.

Run this **once** on any machine where you can receive a Telegram code:

```bash
# Copy .env.example to .env and fill in API_ID, API_HASH, PHONE
cp .env.example .env
nano .env

# Then generate the session
source venv/bin/activate
python generate_session.py
```

Follow the prompts. The script prints a long session string. Copy it and paste it into `.env` as:

```
STRING_SESSION=1BVtsOKABu...
```

After this, the tool runs fully headless.

---

## Configuration

Copy `.env.example` to `.env` and fill in your values:

```bash
cp .env.example .env
nano .env
```

Key settings:

| Variable | Description |
|---|---|
| `API_ID` | Your Telegram API ID |
| `API_HASH` | Your Telegram API hash |
| `STRING_SESSION` | Generated string session (for headless VPS) |
| `PHONE` | Phone number (fallback if no string session) |
| `SOURCE_CHANNEL` | Username or ID of the source channel |
| `DEST_CHANNEL` | Username or ID of your destination channel |
| `KEEP_CAPTION` | `true` to keep captions, `false` to send blank |
| `COPY_TEXT_MESSAGES` | `true` to also copy text-only posts |
| `CAPTION_BLACKLIST` | Comma-separated words to strip from captions |
| `DRY_RUN` | `true` to scan only — no uploads happen |
| `LIMIT` | Max messages to process (0 = all) |
| `START_FROM_MESSAGE_ID` | Start scanning from this message ID |
| `END_AT_MESSAGE_ID` | Stop scanning at this message ID |
| `DELAY_BETWEEN_UPLOADS` | Seconds between uploads (default 2.0) |
| `MAX_RETRIES` | Retry attempts before marking as failed |
| `TEMP_DIR` | Folder for temporary downloaded files |
| `DB_PATH` | SQLite database file path |
| `LOG_FILE` | Log file path |

### Channel ID format

- Public username: `@mychannel`
- Private channel numeric ID: `-1001234567890` (prefix `-100` + channel ID)
- Private invite link: `https://t.me/joinchat/AAAAAAA`

---

## Run the Migration

```bash
source venv/bin/activate
python main.py
```

You'll see an interactive menu:

```
  [1] Start migration  (resets progress tracking)
  [2] Resume migration (continues from last position)
  [3] Test single message
  [4] Show stats
  [5] Retry failed messages
  [0] Exit
```

### Test with a small batch first

Set in `.env`:

```
DRY_RUN=true
LIMIT=10
```

Then run and choose **[1] Start migration**. No messages will be uploaded — you'll see what would happen.

Once satisfied, set `DRY_RUN=false` and `LIMIT=0` and run again.

---

## Resume After a Crash

The tool automatically saves the ID of every processed message to SQLite. If the process stops for any reason:

1. Run `python main.py` again.
2. Choose **[2] Resume migration**.

It picks up from where it left off.

---

## Run in the Background (VPS)

Use `screen` or `nohup` to keep the process running after you disconnect:

```bash
# With screen
screen -S migrator
source venv/bin/activate
python main.py
# Detach: Ctrl+A then D
# Reattach: screen -r migrator

# With nohup (choose option 2 from menu automatically via stdin)
nohup python main.py < /dev/null >> migration_stdout.log 2>&1 &
```

Or create a simple shell wrapper that auto-selects option 2:

```bash
echo "2" | python main.py
```

---

## View Logs

```bash
tail -f migration.log
```

Log prefixes:

| Prefix | Meaning |
|---|---|
| `[SCAN]` | Message detected in source |
| `[DOWNLOAD]` | Media download started/completed |
| `[UPLOAD]` | Media upload started/completed |
| `[SKIP]` | Message skipped (already done or no media) |
| `[FAILED]` | Upload/download failed after all retries |
| `[RESUME]` | Resuming from saved position |
| `[FLOODWAIT]` | Telegram rate limit — sleeping |
| `[DRY_RUN]` | Dry-run mode — would have sent |
| `[RETRY]` | Retrying previously failed messages |

---

## Retry Failed Messages

If some messages failed after all retries, rerun and choose **[5] Retry failed messages**. The tool re-attempts only those messages.

---

## Warnings

> **Only use this tool on channels you own or have explicit permission to migrate.**
>
> Misuse of the Telegram API (scraping public channels without permission, spamming, etc.) violates Telegram's Terms of Service and may result in account bans. This tool deliberately omits any mechanism to bypass Telegram's rate limits or security controls.

- Never share your `STRING_SESSION` — it grants full access to your Telegram account.
- Keep your `.env` file out of version control (it is already in `.gitignore` below).
- Telegram may impose FloodWait delays, especially on large migrations — the tool handles these automatically.

---

## File Structure

```
telegram-migrator/
├── main.py              # CLI entry point + interactive menu
├── config.py            # .env loader and settings
├── session_manager.py   # Telethon client creation and auth
├── migrator.py          # Core migration logic (download + upload loop)
├── caption_cleaner.py   # Caption text cleaning
├── database.py          # SQLite progress tracking
├── logger.py            # Dual console+file logger
├── generate_session.py  # One-time String Session generator
├── requirements.txt     # Python dependencies
├── .env.example         # Template configuration
└── README.md            # This file
```
