"""
caption_cleaner.py - Remove unwanted text from Telegram captions.

Cleans:
  • @username mentions
  • t.me links (and any https://t.me variant)
  • Custom keywords / phrases provided via CAPTION_BLACKLIST env var

Usage:
    from caption_cleaner import clean_caption
    new_caption = clean_caption(original_caption)
"""

import re
from typing import Optional

from config import CAPTION_BLACKLIST

# Matches @username (letters, digits, underscores, 5-32 chars)
_RE_USERNAME = re.compile(r"@[\w]{1,32}", re.IGNORECASE)

# Matches t.me/<anything> or https://t.me/<anything>
_RE_TME = re.compile(
    r"(https?://)?(t\.me|telegram\.me)/[\w/\-@?=&#.]+",
    re.IGNORECASE,
)

# Matches any bare URL (http/https)
_RE_URL = re.compile(r"https?://\S+", re.IGNORECASE)


def _build_blacklist_pattern() -> Optional[re.Pattern]:
    """Compile a single alternation pattern from the blacklist words."""
    if not CAPTION_BLACKLIST:
        return None
    escaped = [re.escape(word) for word in CAPTION_BLACKLIST]
    pattern = "|".join(escaped)
    return re.compile(pattern, re.IGNORECASE)


_RE_BLACKLIST: Optional[re.Pattern] = _build_blacklist_pattern()


def clean_caption(text: Optional[str]) -> str:
    """
    Apply all cleaning rules and return a normalised string.
    Returns empty string if text is None or becomes empty after cleaning.
    """
    if not text:
        return ""

    # 1. Remove t.me / telegram.me links
    text = _RE_TME.sub("", text)

    # 2. Remove remaining bare URLs
    text = _RE_URL.sub("", text)

    # 3. Remove @mentions
    text = _RE_USERNAME.sub("", text)

    # 4. Remove custom blacklist terms
    if _RE_BLACKLIST:
        text = _RE_BLACKLIST.sub("", text)

    # 5. Collapse multiple blank lines and strip leading/trailing whitespace
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()

    return text
