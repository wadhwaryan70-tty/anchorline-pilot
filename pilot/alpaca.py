"""Minimal Alpaca REST client. Paper trading endpoint only."""
from __future__ import annotations

import time
from typing import Any

import requests

from . import config as C

_session = requests.Session()


class AlpacaError(RuntimeError):
    pass


def _headers() -> dict[str, str]:
    return {"APCA-API-KEY-ID": C.ALPACA_KEY, "APCA-API-SECRET-KEY": C.ALPACA_SECRET}


def _req(method: str, base: str, path: str, **kw) -> Any:
    assert "paper-api" in C.ALPACA_TRADING_URL, "only the paper account may be used"
    for attempt in range(3):
        r = _session.request(method, base + path, headers=_headers(), timeout=30, **kw)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code >= 400:
            raise AlpacaError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None
    raise AlpacaError(f"{method} {path} failed after retries")


def trading(method: str, path: str, **kw) -> Any:
    return _req(method, C.ALPACA_TRADING_URL, path, **kw)


def data(path: str, **kw) -> Any:
    return _req("GET", C.ALPACA_DATA_URL, path, **kw)


# ---- account / market ----
def account() -> dict:
    return trading("GET", "/v2/account")


def clock() -> dict:
    return trading("GET", "/v2/clock")


def calendar(start: str, end: str) -> list[dict]:
    return trading("GET", "/v2/calendar", params={"start": start, "end": end})


def positions() -> list[dict]:
    return trading("GET", "/v2/positions")


def asset(symbol: str) -> dict | None:
    try:
        return trading("GET", f"/v2/assets/{symbol}")
    except AlpacaError:
        return None


def orders(status: str = "all", after: str | None = None, symbols: str | None = None) -> list[dict]:
    params: dict[str, Any] = {"status": status, "limit": 500, "nested": "true", "direction": "desc"}
    if after:
        params["after"] = after
    if symbols:
        params["symbols"] = symbols
    return trading("GET", "/v2/orders", params=params)


def get_order(order_id: str) -> dict:
    return trading("GET", f"/v2/orders/{order_id}", params={"nested": "true"})


def cancel_order(order_id: str) -> None:
    try:
        trading("DELETE", f"/v2/orders/{order_id}")
    except AlpacaError:
        pass


def cancel_symbol_orders(symbol: str) -> None:
    """Cancel every open order for a symbol (e.g. the stop/target legs) and wait until gone."""
    for o in orders(status="open", symbols=symbol):
        cancel_order(o["id"])
    for _ in range(10):
        if not orders(status="open", symbols=symbol):
            return
        time.sleep(1)


def submit_order(body: dict) -> dict:
    if C.DRY_RUN:
        print("[DRY_RUN] order", body)
        return {"id": f"dry-{int(time.time()*1000)}", "status": "accepted", **body}
    return trading("POST", "/v2/orders", json=body)


def buy_bracket(symbol: str, qty: int, stop_price: float, target_price: float, client_id: str) -> dict:
    return submit_order({
        "symbol": symbol, "qty": str(qty), "side": "buy", "type": "market",
        "time_in_force": "gtc", "order_class": "bracket", "client_order_id": client_id,
        "take_profit": {"limit_price": f"{target_price:.2f}"},
        "stop_loss": {"stop_price": f"{stop_price:.2f}"},
    })


def sell_market(symbol: str, qty: int, client_id: str) -> dict:
    return submit_order({
        "symbol": symbol, "qty": str(qty), "side": "sell", "type": "market",
        "time_in_force": "day", "client_order_id": client_id,
    })


def protect_oco(symbol: str, qty: int, stop_price: float, target_price: float, client_id: str) -> dict:
    """Re-attach a stop-loss/take-profit pair to an existing long position."""
    return submit_order({
        "symbol": symbol, "qty": str(qty), "side": "sell", "type": "limit",
        "time_in_force": "gtc", "order_class": "oco", "client_order_id": client_id,
        "take_profit": {"limit_price": f"{target_price:.2f}"},
        "stop_loss": {"stop_price": f"{stop_price:.2f}"},
    })


# ---- market data ----
def snapshots(symbols: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(0, len(symbols), 100):
        chunk = symbols[i:i + 100]
        res = data("/v2/stocks/snapshots", params={"symbols": ",".join(chunk), "feed": C.ALPACA_DATA_FEED})
        out.update({k: v for k, v in (res or {}).items() if v})
    return out


def snapshot_price(snap: dict) -> float | None:
    for key, field in (("latestTrade", "p"), ("minuteBar", "c"), ("dailyBar", "c"), ("prevDailyBar", "c")):
        v = (snap.get(key) or {}).get(field)
        if v:
            return float(v)
    return None


def snapshot_change_pct(snap: dict) -> float | None:
    price = snapshot_price(snap)
    prev = (snap.get("prevDailyBar") or {}).get("c")
    if price and prev:
        return (price / float(prev) - 1) * 100
    return None


def latest_price(symbol: str) -> float | None:
    snap = snapshots([symbol]).get(symbol)
    return snapshot_price(snap) if snap else None


def bars(symbol: str, start_iso: str, timeframe: str = "15Min") -> list[dict]:
    out, token = [], None
    for _ in range(10):
        params = {"timeframe": timeframe, "start": start_iso, "limit": 10000, "feed": C.ALPACA_DATA_FEED,
                  "adjustment": "all"}
        if token:
            params["page_token"] = token
        res = data(f"/v2/stocks/{symbol}/bars", params=params)
        out.extend(res.get("bars") or [])
        token = res.get("next_page_token")
        if not token:
            break
    return out


def portfolio_history(start_iso: str, timeframe: str = "15Min") -> dict:
    return trading("GET", "/v2/account/portfolio/history",
                   params={"start": start_iso, "timeframe": timeframe, "intraday_reporting": "market_hours",
                           "pnl_reset": "no_reset"})


def news(start_iso: str, limit_pages: int = 4) -> list[dict]:
    items: list[dict] = []
    token = None
    for _ in range(limit_pages):
        params = {"start": start_iso, "limit": 50, "sort": "desc", "include_content": "false"}
        if token:
            params["page_token"] = token
        res = data("/v1beta1/news", params=params)
        items.extend(res.get("news", []))
        token = res.get("next_page_token")
        if not token:
            break
    return items
