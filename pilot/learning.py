"""Source trust: a source that keeps leading the system wrong counts for less over time.

After each trade closes, its result is compared with the S&P 500 (SPY) over the same
holding period (excess return). Every source the trade cited moves its trust score
towards 0.5 + 0.5*tanh(excess / 2%): a +2% excess pulls it towards ~0.88, a -2% excess
towards ~0.12. The score then:
  * scales position size (multiplier 0.5x at trust 0 ... 1.5x at trust 1),
  * is shown to the model next to every headline from that source,
  * drops the source entirely once it has >= 3 trades and trust < 0.30.
"""
from __future__ import annotations

import math

from . import config as C
from . import llm, store

PRIORS = {"sec": 0.60, "alpaca": 0.55, "fed": 0.50}
ALPHA = 0.30  # learning rate per closed trade


def record(source: str) -> dict:
    trust = store.load("trust")
    if source not in trust:
        prior = PRIORS.get(source.split(":")[0], 0.5)
        trust[source] = {"score": prior, "prior": prior, "n": 0, "wins": 0, "sum_excess": 0.0, "history": []}
    return trust[source]


def score(source: str) -> float:
    return record(source)["score"]


def size_multiplier(sources: list[str]) -> float:
    if not sources:
        return 1.0
    return 0.5 + sum(score(s) for s in sources) / len(sources)


def excluded(source: str) -> bool:
    r = record(source)
    return r["n"] >= 3 and r["score"] < 0.30


def update_from_trade(trade: dict) -> None:
    excess = trade.get("excess_pct")
    if excess is None:
        return
    target = 0.5 + 0.5 * math.tanh(excess / 2.0)
    for src in set(trade.get("sources", [])):
        r = record(src)
        before = r["score"]
        r["score"] = round((1 - ALPHA) * before + ALPHA * target, 4)
        r["n"] += 1
        r["wins"] += 1 if excess > 0 else 0
        r["sum_excess"] = round(r["sum_excess"] + excess, 4)
        r["history"].append({"trade": trade["id"], "excess_pct": excess, "before": before,
                             "after": r["score"], "ts": trade.get("closed_at")})


LESSON_SCHEMA = {
    "type": "object",
    "properties": {"lessons": {"type": "array", "items": {
        "type": "object",
        "properties": {"trade_id": {"type": "string"}, "lesson": {"type": "string"}},
        "required": ["trade_id", "lesson"], "additionalProperties": False}}},
    "required": ["lessons"], "additionalProperties": False,
}


def write_lessons(trades: list[dict]) -> None:
    """One short post-mortem per newly closed trade; recent lessons go into later prompts."""
    todo = [t for t in trades if t["status"] == "closed" and not t.get("lesson")]
    if not todo:
        return
    brief = [{k: t.get(k) for k in ("id", "symbol", "reason", "catalyst_type", "sources", "entry_price",
                                     "exit_price", "ret_pct", "spy_ret_pct", "excess_pct", "exit_reason",
                                     "opened_at", "closed_at")} for t in todo]
    try:
        res = llm.ask_json(
            "post_trade_lessons",
            "You review closed paper trades of a news-driven trading pilot. For each trade write one "
            "sentence (max 35 words) on what the outcome teaches about the news source or catalyst type, "
            "e.g. whether that kind of headline was already priced in. Be concrete, no platitudes.",
            str(brief), LESSON_SCHEMA, effort="low", max_tokens=4000)
        by_id = {x["trade_id"]: x["lesson"] for x in res["lessons"]}
    except Exception as exc:
        by_id = {}
        print("lessons failed:", exc)
    lessons = store.load("lessons")
    for t in todo:
        t["lesson"] = by_id.get(t["id"]) or (
            f"{t['symbol']}: {t.get('catalyst_type','news')} trade returned {t.get('ret_pct')}% "
            f"({t.get('excess_pct')}% vs SPY), exit by {t.get('exit_reason')}.")
        lessons.append({"ts": C.iso(C.now_utc()), "trade": t["id"], "lesson": t["lesson"]})
