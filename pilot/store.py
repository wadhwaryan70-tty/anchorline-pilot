"""Tiny JSON-file state store. State lives in state/*.json and is committed to git after
each run, so every decision the system ever made stays in the repository history."""
from __future__ import annotations

import json
from typing import Any

from .config import CONFIG_DIR, STATE_DIR

DEFAULTS: dict[str, Any] = {
    "trades": [],        # every trade, open and closed, with its reason and news
    "trust": {},         # source id -> trust record
    "rules": None,       # current pilot conditions (seeded from config/rules_default.json)
    "rules_log": [],     # every change to the conditions and which email caused it
    "inbox": [],         # every email read and what the system did with it
    "costs": [],         # every LLM call and what it cost
    "runs": [],          # one line per scheduled run
    "equity": [],        # portfolio snapshots
    "reports": {},       # date -> report sent
    "seen_news": [],     # news ids already shown to the model
    "scans": [],         # every news scan: what was considered, bought, passed on and why
    "lessons": [],       # post-trade lessons, fed back into later decisions
    "meta": {},          # misc (last scan time, alerts sent...)
}

_cache: dict[str, Any] = {}


def load(name: str) -> Any:
    if name in _cache:
        return _cache[name]
    path = STATE_DIR / f"{name}.json"
    if path.exists():
        data = json.loads(path.read_text())
    elif name == "rules":
        data = json.loads((CONFIG_DIR / "rules_default.json").read_text())
    else:
        default = DEFAULTS[name]
        data = json.loads(json.dumps(default))
    _cache[name] = data
    return data


def save_all() -> None:
    STATE_DIR.mkdir(exist_ok=True)
    caps = {"runs": 600, "seen_news": 4000, "scans": 300, "equity": 3000}
    for name, data in _cache.items():
        if name in caps and isinstance(data, list):
            del data[: max(0, len(data) - caps[name])]
        (STATE_DIR / f"{name}.json").write_text(json.dumps(data, indent=1, default=str))


def reset_cache() -> None:
    _cache.clear()


def load_config(name: str) -> Any:
    return json.loads((CONFIG_DIR / f"{name}.json").read_text())
