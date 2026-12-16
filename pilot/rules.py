"""The pilot's conditions as a structured, validated config.

Changes arrive by email from Karthik (see inbox.py). The model turns the email into a list
of {param, value} changes; this module checks each one against SPEC and applies it, so a
misread email can never produce an out-of-range or unknown setting. Anything the structured
parameters can't express is kept as a free-text instruction that is given to the model in
every later trading decision.
"""
from __future__ import annotations

import json
import re
from typing import Any

from . import config as C
from . import store

# param -> (type, min, max, description). min/max apply to numbers.
SPEC: dict[str, tuple[str, float | None, float | None, str]] = {
    "max_position_pct": ("number", 0.5, 25, "Max % of portfolio in any single stock"),
    "target_position_pct": ("number", 0.5, 25, "Normal size of a new position, % of portfolio"),
    "min_cash_pct": ("number", 0, 95, "Cash that must always remain, % of portfolio"),
    "max_gross_exposure_pct": ("number", 0, 100, "Max % of portfolio invested in total"),
    "max_hold_days": ("int", 1, 10, "Positions must be sold within this many trading days"),
    "max_open_positions": ("int", 0, 40, "Max number of positions at once"),
    "max_new_trades_per_day": ("int", 0, 40, "Max new positions opened per day"),
    "min_conviction": ("number", 0, 1, "Minimum model conviction (0-1) to trade"),
    "stop_loss_pct": ("number", 0.5, 30, "Stop-loss distance below entry, %"),
    "take_profit_pct": ("number", 0.5, 100, "Take-profit distance above entry, %"),
    "max_chase_pct": ("number", 1, 100, "Skip a stock already up more than this % today"),
    "min_price": ("number", 0, 5000, "Minimum share price"),
    "daily_loss_limit_pct": ("number", 0.5, 50, "Stop opening positions if portfolio is down this % today"),
    "trading_paused": ("bool", None, None, "If true, open no new positions (exits still run)"),
    "earliest_entry_et": ("hhmm", None, None, "No entries before this New York time"),
    "no_new_entries_after_et": ("hhmm", None, None, "No entries after this New York time"),
    "allow_etfs": ("bool", None, None, "Whether ETFs may be bought"),
    "blocked_symbols": ("symbols", None, None, "Tickers that must not be held or bought"),
    "allowed_symbols": ("symbols", None, None, "If non-empty, only these tickers may be bought"),
    "excluded_sectors": ("strings", None, None, "Sectors/industries that must not be bought"),
    "report_extra_recipients": ("emails", None, None, "Extra report recipients (same domain only)"),
    "instructions": ("strings", None, None, "Free-text standing instructions for the trader"),
}


def current() -> dict:
    return store.load("rules")


def describe_spec() -> str:
    return "\n".join(f"- {k} ({t}): {d}" for k, (t, _, _, d) in SPEC.items())


def _coerce(param: str, raw: Any) -> Any:
    typ, lo, hi, _ = SPEC[param]
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            pass
    if typ in ("number", "int"):
        v = float(str(raw).strip().rstrip("%"))
        if lo is not None and v < lo or hi is not None and v > hi:
            raise ValueError(f"{v} is outside the allowed range {lo}-{hi}")
        return int(round(v)) if typ == "int" else v
    if typ == "bool":
        if isinstance(raw, bool):
            return raw
        s = str(raw).strip().lower()
        if s in ("true", "yes", "1", "on"):
            return True
        if s in ("false", "no", "0", "off"):
            return False
        raise ValueError("expected true/false")
    if typ == "hhmm":
        s = str(raw).strip()
        if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", s):
            raise ValueError("expected HH:MM New York time")
        return s.zfill(5)
    items = raw if isinstance(raw, list) else [x for x in re.split(r"[,\n]", str(raw)) if x.strip()]
    items = [str(x).strip() for x in items if str(x).strip()]
    if typ == "symbols":
        items = [x.upper().lstrip("$") for x in items]
        bad = [x for x in items if not re.fullmatch(r"[A-Z.]{1,6}", x)]
        if bad:
            raise ValueError(f"not tickers: {bad}")
    if typ == "emails":
        allowed_domain = C.REPORT_TO.rsplit("@", 1)[-1].lower()
        bad = [x for x in items if not x.lower().endswith("@" + allowed_domain)]
        if bad:
            raise ValueError(f"only @{allowed_domain} addresses may receive reports: {bad}")
    return items


def apply_changes(changes: list[dict], source: str, summary: str) -> tuple[list[dict], list[dict]]:
    """changes: [{param, value, mode}] where mode is set|add|remove (lists only).
    Returns (applied, rejected)."""
    rules = current()
    applied, rejected = [], []
    for ch in changes:
        param, mode = ch.get("param", ""), (ch.get("mode") or "set").lower()
        if param not in SPEC:
            rejected.append({**ch, "why": "not a supported setting"})
            continue
        try:
            value = _coerce(param, ch.get("value"))
        except (ValueError, TypeError) as exc:
            rejected.append({**ch, "why": str(exc)})
            continue
        old = rules.get(param)
        if isinstance(value, list) and mode in ("add", "remove"):
            cur = list(old or [])
            if mode == "add":
                value = cur + [v for v in value if v not in cur]
            else:
                value = [v for v in cur if v not in value]
        rules[param] = value
        applied.append({"param": param, "old": old, "new": value})
    if applied:
        # keep sizing internally consistent
        rules["target_position_pct"] = min(rules["target_position_pct"], rules["max_position_pct"] * 0.8)
        rules["version"] = int(rules.get("version", 1)) + 1
        store.load("rules_log").append({
            "ts": C.iso(C.now_utc()), "version": rules["version"], "source": source,
            "summary": summary, "applied": applied, "rejected": rejected,
        })
    return applied, rejected
