"""
Runtime configuration loaded from environment variables / .env file.

All values are module-level constants populated at import time.
Add new settings here; never read os.getenv() outside this module.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

from .models import LEVEL_LABELS

load_dotenv()

# ── Models ────────────────────────────────────────────────────────────────────

OLLAMA_FORMAT_MODEL: str = os.getenv("OLLAMA_FORMAT_MODEL", "qwen3:8b")
"""Ollama model used for BTWB text formatting (text-only, no image input needed)."""

OLLAMA_TEXT_MODEL: str = os.getenv("OLLAMA_TEXT_MODEL", "qwen3:8b")
"""Ollama model used to parse UI accessibility text dumps (text-only, no vision needed)."""

OLLAMA_FALLBACK_TEXT_MODEL: str | None = os.getenv("OLLAMA_FALLBACK_TEXT_MODEL") or None
"""Fallback model for text parsing when the primary returns zero blocks. Set to empty to disable."""

OLLAMA_NUM_CTX: int = int(os.getenv("OLLAMA_NUM_CTX", "16384"))
"""Context window (tokens) for every Ollama call.

qwen3:8b's modelfile pins no num_ctx, so Ollama falls back to a small default
(~4K). The parse_day prompt (~3.7K tokens) plus a day's text dump can exceed that
and silently truncate the START of the instruction prompt. 16384 covers the
largest real input with headroom and stays well under the model's 40960 max."""

OLLAMA_KEEP_ALIVE: str = os.getenv("OLLAMA_KEEP_ALIVE", "10m")
"""How long Ollama keeps the model resident between calls. The server already
defaults to 5m; this is insurance for a manual preview-then-post-later workflow.
Also keeps one slot warm so the analyse prompt's instruction prefix stays cached
across the day-by-day loop (sequential calls reuse it; do not run concurrently)."""

# ── BTWB credentials ──────────────────────────────────────────────────────────

BTWB_EMAIL: str = os.getenv("BTWB_EMAIL", "")
BTWB_PASSWORD: str = os.getenv("BTWB_PASSWORD", "")

BTWB_TRACK_ID: str = os.getenv("BTWB_TRACK_ID", "")
"""Personal track ID used to filter the calendar duplicate-check.
   Visible in the BTWB planning URL as '?t=<id>' after clicking a day."""

# ── Garmin Connect ────────────────────────────────────────────────────────────

GARMIN_TOKENSTORE: str = os.path.expanduser(os.getenv("GARMIN_TOKENSTORE", "~/.garminconnect"))
"""Directory holding the Garmin refresh tokens written by `garmin-login`.

Outside the repo by default: the tokens are as good as the password for reading
the account, and they must survive a clone or a clean checkout."""

MIN_BIKE_KM: float = float(os.getenv("MIN_BIKE_KM", "10"))
"""Ride distance below which a ride counts as travel rather than training.

Short rides repeat twice a day — out to the box and back — and one BTWB entry per
leg buries the real rides. Below this, a day's rides are logged as one merged
entry instead."""

# ── ADB / capture ─────────────────────────────────────────────────────────────

ANDROID_SERIAL: str | None = os.getenv("ANDROID_SERIAL") or None
"""ADB device serial — leave empty to auto-select the only connected device."""

ADB_WIFI_HOST: str = os.getenv("ADB_WIFI_HOST", "")
"""The phone's Wi-Fi IP address, tried when adb lists no phone — leave empty for USB only."""

ADB_WIFI_PORT: int = int(os.getenv("ADB_WIFI_PORT", "5555"))
"""5555 after `adb tcpip 5555`; otherwise the port shown on the Wireless debugging screen."""

MAX_SCROLLS: int = int(os.getenv("MAX_SCROLLS", "10"))
"""Maximum scrolls per day; capture stops earlier when content ends."""

SCROLL_DISTANCE: float = float(os.getenv("SCROLL_DISTANCE", "0.3"))
"""Fraction of screen height scrolled per swipe (smaller → more overlap)."""

DAY_TAB_Y: int = int(os.getenv("DAY_TAB_Y", "0"))
"""Pixel Y-coordinate of the Strivee day-tab strip used for week/day navigation taps.
Set to 0 to fall back to a screen-fraction estimate (int(h * 0.21)).
Tune once per device — 500 works well on a 1080x2400 screen."""

# ── Unattended runs ───────────────────────────────────────────────────────────

_default_level_raw = os.getenv("DEFAULT_LEVEL", "rx")
DEFAULT_LEVEL: str = _default_level_raw.strip().lower().replace("+", "_plus")
"""Level posted by `run --non-interactive`: rx, inter+ or inter. A block that does not
publish it gets the next harder level it does publish."""
if DEFAULT_LEVEL not in LEVEL_LABELS:
    raise ValueError(f"DEFAULT_LEVEL={_default_level_raw!r} — expected rx, inter+ or inter")

# ── Block filtering ───────────────────────────────────────────────────────────

_excluded_raw = os.getenv(
    "EXCLUDED_BLOCKS",
    "Hebdomadaire,GROUPE WHATS APP EMF,Warm-up,Swim Workout,Sport simulation",
)
EXCLUDED_BLOCKS: list[str] = [b.strip() for b in _excluded_raw.split(",") if b.strip()]
"""Block names (prefix-matched, case-insensitive) to drop from parsed results."""

# ── Paths ─────────────────────────────────────────────────────────────────────

DATA_DIR: Path = Path(os.getenv("DATA_DIR", "data"))
"""Root directory for the hand-maintained accessory tables (`exercise_pool.json`,
`movement_muscles.json`). Checked into the repo and edited by hand, unlike the
cache directories below."""

CAPTURES_DIR: Path = Path(os.getenv("CAPTURES_DIR", "captures"))
"""Root directory for raw ADB screenshots (PNG files, one sub-folder per week)."""

PARSED_DIR: Path = Path(os.getenv("PARSED_DIR", "parsed"))
"""Root directory for vision-parsed JSON cache (one sub-folder per week)."""

LOGS_DIR: Path = Path(os.getenv("LOGS_DIR", "logs"))
"""Root directory for the dated log each `run` writes."""

GARMIN_DIR: Path = Path(os.getenv("GARMIN_DIR", "garmin"))
"""Root directory for the raw Garmin activity cache (one sub-folder per week)."""

FORMATTED_DIR: Path = Path(os.getenv("FORMATTED_DIR", "formatted"))
"""Root directory for the cleaned+LLM-formatted block cache (one sub-folder per
week). Lets `post` reuse `preview`'s formatting instead of re-running the LLM."""
