"""Settings, paths and time helpers. Everything secret comes from environment variables."""
from __future__ import annotations

import os
from datetime import date, datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "state"
CONFIG_DIR = ROOT / "config"
DOCS_DIR = ROOT / "docs"

ET = ZoneInfo("America/New_York")
IST = ZoneInfo("Asia/Kolkata")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# --- Broker (paper only: the live endpoint is never used) ---
ALPACA_KEY = env("ALPACA_API_KEY_ID")
ALPACA_SECRET = env("ALPACA_API_SECRET_KEY")
ALPACA_TRADING_URL = "https://paper-api.alpaca.markets"
ALPACA_DATA_URL = "https://data.alpaca.markets"
ALPACA_DATA_FEED = env("ALPACA_DATA_FEED", "iex")  # the free plan serves IEX quotes

# --- LLM ---
ANTHROPIC_MODEL = env("ANTHROPIC_MODEL", "claude-opus-5-5")
# $ per million tokens (input, output) used for the daily cost figure
MODEL_PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}

# --- Email ---
EMAIL_ADDRESS = env("EMAIL_ADDRESS")
EMAIL_APP_PASSWORD = env("EMAIL_APP_PASSWORD")
SMTP_HOST = env("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(env("SMTP_PORT", "587"))
IMAP_HOST = env("IMAP_HOST", "imap.gmail.com")
REPORT_TO = env("REPORT_TO", "squad_1@pg27.mesaschool.co")
# Only these addresses may change the pilot's conditions.
AUTHORIZED_SENDERS = [
    a.strip().lower() for a in env("AUTHORIZED_SENDERS", REPORT_TO).split(",") if a.strip()
]
# Require SPF/DKIM/DMARC pass on instructions (protects against spoofed "From:" lines)
REQUIRE_EMAIL_AUTH = env("REQUIRE_EMAIL_AUTH", "1") == "1"

# --- News ---
SEC_USER_AGENT = env("SEC_USER_AGENT", "AnchorlinePilot research-bot")

# --- Pilot ---
PILOT_START = date.fromisoformat(env("PILOT_START", "2026-12-14"))
PILOT_END = date.fromisoformat(env("PILOT_END", "2026-12-18"))
STARTING_EQUITY = float(env("STARTING_EQUITY", "100000"))
TARGET_COMPLETED_TRADES = int(env("TARGET_COMPLETED_TRADES", "20"))
DASHBOARD_URL = env("DASHBOARD_URL", "")
REPO_URL = env("REPO_URL", "")

DRY_RUN = env("DRY_RUN", "0") == "1"  # no orders, no emails: everything is printed


def now_utc() -> datetime:
    override = env("NOW_OVERRIDE")  # for tests: ISO time
    if override:
        return datetime.fromisoformat(override).astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def now_et() -> datetime:
    return now_utc().astimezone(ET)


def et_time(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_ts(s: str) -> datetime:
    """Parse ISO timestamps, including Alpaca's nanosecond 'Z' form."""
    import re
    s = str(s).replace("Z", "+00:00")
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
