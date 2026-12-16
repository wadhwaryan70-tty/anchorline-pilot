"""Claude calls with JSON-schema output, and a cost record for every call."""
from __future__ import annotations

import json

import anthropic

from . import config as C
from . import store

_client: anthropic.Anthropic | None = None


class LLMError(RuntimeError):
    pass


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def _record_cost(purpose: str, model: str, usage) -> float:
    pin, pout = C.MODEL_PRICES.get(model, C.MODEL_PRICES["claude-opus-5-5"])
    inp = getattr(usage, "input_tokens", 0) or 0
    out = getattr(usage, "output_tokens", 0) or 0
    cread = getattr(usage, "cache_read_input_tokens", 0) or 0
    cwrite = getattr(usage, "cache_creation_input_tokens", 0) or 0
    cost = (inp * pin + out * pout + cread * pin * 0.05 + cwrite * pin * 1.25) / 1_000_000
    now = C.now_utc()
    store.load("costs").append({
        "ts": C.iso(now), "date_et": now.astimezone(C.ET).date().isoformat(), "purpose": purpose,
        "model": model, "input_tokens": inp + cread + cwrite, "output_tokens": out,
        "cost_usd": round(cost, 5),
    })
    return cost


def ask_json(purpose: str, system: str, user: str, schema: dict, effort: str = "medium",
             max_tokens: int = 16000) -> dict:
    params = dict(
        model=C.ANTHROPIC_MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    try:
        # Server-side fallback: if a safety classifier declines, the API retries on another model.
        resp = client().beta.messages.create(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **params)
    except (TypeError, anthropic.BadRequestError):
        resp = client().messages.create(**params)
    _record_cost(purpose, resp.model or C.ANTHROPIC_MODEL, resp.usage)
    if resp.stop_reason == "refusal":
        raise LLMError(f"{purpose}: model declined")
    if resp.stop_reason == "max_tokens":
        raise LLMError(f"{purpose}: output truncated")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMError(f"{purpose}: bad JSON ({exc})") from exc
