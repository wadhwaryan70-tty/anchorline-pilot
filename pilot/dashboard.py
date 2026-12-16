"""Writes docs/data.json, which the static dashboard (docs/index.html) renders."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone

from . import alpaca, learning, rules, store, trader
from . import config as C


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _series() -> list[dict]:
    """Portfolio value and SPY, every 15 minutes since the pilot started."""
    start = C.PILOT_START.isoformat() + "T14:30:00Z"
    try:
        ph = alpaca.portfolio_history(start)
        pts = [(datetime.fromtimestamp(ts, tz=timezone.utc), eq)
               for ts, eq in zip(ph.get("timestamp") or [], ph.get("equity") or []) if eq]
    except Exception:
        pts = [(datetime.fromisoformat(e["ts"]), e["equity"]) for e in store.load("equity")]
    try:
        spy = {datetime.fromisoformat(b["t"].replace("Z", "+00:00")): b["c"] for b in alpaca.bars("SPY", start)}
    except Exception:
        spy = {}
    spy_times = sorted(spy)
    out, j, last_spy = [], 0, None
    for ts, eq in sorted(pts):
        while j < len(spy_times) and spy_times[j] <= ts:
            last_spy = spy[spy_times[j]]
            j += 1
        out.append({"t": ts.isoformat(), "equity": round(eq, 2), "spy": last_spy})
    return out


def build() -> None:
    acct = alpaca.account()
    positions = alpaca.positions()
    authorized = set(C.AUTHORIZED_SENDERS)
    trust = store.load("trust")
    for t in store.load("trades"):
        for s in t.get("sources", []):
            learning.record(s)
    costs_by_day: dict[str, dict] = defaultdict(lambda: {"cost_usd": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0})
    for c in store.load("costs"):
        d = costs_by_day[c["date_et"]]
        d["cost_usd"] += c["cost_usd"]
        d["calls"] += 1
        d["input_tokens"] += c["input_tokens"]
        d["output_tokens"] += c["output_tokens"]
    data = {
        "generated_at": C.iso(C.now_utc()),
        "pilot": {"start": C.PILOT_START.isoformat(), "end": C.PILOT_END.isoformat(),
                  "starting_equity": C.STARTING_EQUITY, "target_completed": C.TARGET_COMPLETED_TRADES,
                  "model": C.ANTHROPIC_MODEL, "repo": C.REPO_URL},
        "account": {k: _f(acct.get(k)) for k in ("equity", "cash", "last_equity", "long_market_value", "buying_power")},
        "positions": [{"symbol": p["symbol"], "qty": _f(p["qty"]), "avg_entry": _f(p["avg_entry_price"]),
                       "price": _f(p["current_price"]), "market_value": _f(p["market_value"]),
                       "unrealized_pl": _f(p["unrealized_pl"]), "unrealized_plpc": _f(p["unrealized_plpc"]) * 100}
                      for p in positions],
        "series": _series(),
        "trades": store.load("trades"),
        "completed": len(trader.completed_trades()),
        "scans": store.load("scans")[-80:],
        "rules": rules.current(),
        "rules_log": store.load("rules_log"),
        "inbox": [{"from": e["from"] if e["from"] in authorized else "(other sender) @" + e["from"].split("@")[-1],
                   "subject": e["subject"], "date": e["date"], "status": e["status"],
                   "action": e.get("action"), "summary": e.get("summary"), "auth": e.get("auth")}
                  for e in store.load("inbox")],
        "costs_by_day": [{"date": k, **{kk: round(vv, 4) if isinstance(vv, float) else vv for kk, vv in v.items()}}
                         for k, v in sorted(costs_by_day.items())],
        "trust": [{"source": k, "score": v["score"], "prior": v["prior"], "n": v["n"], "wins": v["wins"],
                   "avg_excess": round(v["sum_excess"] / v["n"], 3) if v["n"] else None,
                   "excluded": learning.excluded(k)} for k, v in sorted(trust.items())],
        "lessons": store.load("lessons")[-30:],
        "reports": store.load("reports"),
        "runs": store.load("runs")[-40:],
        "families": store.load_config("families"),
    }
    C.DOCS_DIR.mkdir(exist_ok=True)
    (C.DOCS_DIR / "data.json").write_text(json.dumps(data, default=str))
