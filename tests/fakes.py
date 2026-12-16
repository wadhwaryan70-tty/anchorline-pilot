"""In-memory stand-ins for Alpaca, the news feeds, email and Claude, so the whole pilot can
be exercised offline: python -m unittest discover tests"""
from __future__ import annotations

import itertools
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from pilot import alpaca, config as C, inbox, llm, mail, news, store

_ids = itertools.count(1)


class FakeBroker:
    def __init__(self):
        self.cash = 100000.0
        self.last_equity = 100000.0
        self.prices = {"SPY": 600.0, "ACME": 50.0, "BOLT": 20.0, "CRWN": 10.0}
        self.pos: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.is_open = True

    # --- account ---
    def equity(self):
        return self.cash + sum(p["qty"] * self.prices[s] for s, p in self.pos.items())

    def account(self):
        lmv = sum(p["qty"] * self.prices[s] for s, p in self.pos.items())
        return {"equity": str(self.equity()), "cash": str(self.cash), "last_equity": str(self.last_equity),
                "long_market_value": str(lmv), "buying_power": str(self.cash * 2)}

    def positions(self):
        return [{"symbol": s, "qty": str(p["qty"]), "avg_entry_price": str(p["avg"]),
                 "current_price": str(self.prices[s]), "market_value": str(p["qty"] * self.prices[s]),
                 "unrealized_pl": str((self.prices[s] - p["avg"]) * p["qty"]),
                 "unrealized_plpc": str(self.prices[s] / p["avg"] - 1)} for s, p in self.pos.items()]

    # --- orders ---
    def submit(self, body):
        oid = f"o{next(_ids)}"
        now = C.iso(C.now_utc())
        o = {"id": oid, "status": "new", "submitted_at": now, "filled_at": None, "filled_qty": "0",
             "filled_avg_price": None, "legs": [], **body}
        qty = int(body["qty"])
        sym = body["symbol"]
        if body["side"] == "buy":
            px = self.prices[sym]
            assert qty * px <= self.cash, "fake broker: would go negative cash"
            self.cash -= qty * px
            p = self.pos.setdefault(sym, {"qty": 0, "avg": px})
            p["qty"] += qty
            o.update(status="filled", filled_at=now, filled_qty=str(qty), filled_avg_price=str(px))
            if body.get("order_class") == "bracket":
                o["legs"] = [
                    {"id": f"o{next(_ids)}", "side": "sell", "type": "limit", "status": "held", "symbol": sym,
                     "qty": str(qty), "limit_price": body["take_profit"]["limit_price"], "filled_at": None},
                    {"id": f"o{next(_ids)}", "side": "sell", "type": "stop", "status": "held", "symbol": sym,
                     "qty": str(qty), "stop_price": body["stop_loss"]["stop_price"], "filled_at": None}]
        elif body.get("type") == "market":
            self._sell(sym, qty, o)
        else:  # oco protect order: rests until one leg triggers
            o["legs"] = [
                {"id": f"o{next(_ids)}", "side": "sell", "type": "limit", "status": "held", "symbol": sym,
                 "qty": str(qty), "limit_price": body["take_profit"]["limit_price"], "filled_at": None},
                {"id": f"o{next(_ids)}", "side": "sell", "type": "stop", "status": "held", "symbol": sym,
                 "qty": str(qty), "stop_price": body["stop_loss"]["stop_price"], "filled_at": None}]
        self.orders[oid] = o
        return o

    def _sell(self, sym, qty, o):
        px = self.prices[sym]
        self.cash += qty * px
        self.pos[sym]["qty"] -= qty
        if self.pos[sym]["qty"] <= 0:
            del self.pos[sym]
        o.update(status="filled", filled_at=C.iso(C.now_utc()), filled_qty=str(qty), filled_avg_price=str(px))

    def trigger_stops(self):
        for o in self.orders.values():
            for leg in o.get("legs", []):
                if leg["status"] != "held" or leg["symbol"] not in self.pos:
                    continue
                px = self.prices[leg["symbol"]]
                if (leg["type"] == "stop" and px <= float(leg["stop_price"])) or \
                        (leg["type"] == "limit" and px >= float(leg["limit_price"])):
                    self._sell(leg["symbol"], int(leg["qty"]), leg)
                    for other in o["legs"]:
                        if other is not leg:
                            other["status"] = "canceled"
                    if o["status"] == "new":
                        o["status"] = "filled"

    def list_orders(self, status="all", after=None, symbols=None):
        out = []
        for o in self.orders.values():
            if symbols and o["symbol"] != symbols:
                continue
            open_ = o["status"] in ("new", "held", "accepted") or any(l["status"] == "held" for l in o["legs"])
            if status == "open" and not open_:
                continue
            if status == "closed" and open_:
                continue
            if after and o["submitted_at"] < after:
                continue
            out.append(o)
        return out

    def cancel(self, oid):
        o = self.orders.get(oid)
        if o:
            if o["status"] == "new":
                o["status"] = "canceled"
            for leg in o["legs"]:
                if leg["status"] == "held":
                    leg["status"] = "canceled"


def install(tmp: Path, broker: FakeBroker, decision: dict, email_msgs: list[dict], email_reply: dict):
    """Point the pilot at the fakes and at a temporary state folder."""
    store.STATE_DIR = tmp / "state"
    C.DOCS_DIR = tmp / "docs"
    store.reset_cache()
    C.EMAIL_ADDRESS = "pilot@example.com"
    alpaca.account = broker.account
    alpaca.positions = broker.positions
    alpaca.clock = lambda: {"is_open": broker.is_open}
    days = [date(2026, 12, d) for d in (10, 11, 14, 15, 16, 17, 18, 21, 22, 23, 24, 28)]
    alpaca.calendar = lambda s, e: [{"date": d.isoformat()} for d in days]
    alpaca.submit_order = broker.submit
    alpaca.orders = broker.list_orders
    alpaca.get_order = lambda oid: broker.orders[oid]
    alpaca.cancel_order = broker.cancel
    alpaca.asset = lambda s: {"tradable": True, "status": "active", "class": "us_equity", "name": s + " Inc"}
    alpaca.snapshots = lambda syms: {s: {"latestTrade": {"p": broker.prices[s]}, "prevDailyBar": {"c": broker.prices[s]}}
                                     for s in syms if s in broker.prices}
    alpaca.latest_price = lambda s: broker.prices.get(s)
    alpaca.bars = lambda s, start, timeframe="15Min": [
        {"t": "2026-12-16T15:00:00Z", "c": 600.0}, {"t": "2026-12-16T16:00:00Z", "c": 603.0}]
    alpaca.portfolio_history = lambda start, timeframe="15Min": {
        "timestamp": [int(datetime(2026, 12, 16, 15, tzinfo=timezone.utc).timestamp()),
                      int(datetime(2026, 12, 16, 16, tzinfo=timezone.utc).timestamp())],
        "equity": [100000.0, broker.equity()]}
    news.gather = lambda since: ([
        {"id": "alpaca-1", "source": "alpaca:benzinga", "source_label": "Benzinga via Alpaca News",
         "headline": "ACME beats Q3 estimates, raises FY guidance 8%", "summary": "...",
         "url": "https://example.com/acme", "symbols": ["ACME"], "published": C.iso(C.now_utc()), "kind": "company"},
        {"id": "sec-1", "source": "sec:8-K:1.01", "source_label": "SEC EDGAR 8-K",
         "headline": "Bolt Corp (BOLT) filed an 8-K: Item 1.01", "summary": "",
         "url": "https://www.sec.gov/x", "symbols": ["BOLT"], "published": C.iso(C.now_utc()), "kind": "company"},
    ], [])
    news.enrich_sec_text = lambda item: item.update(summary="Bolt signs $400m supply deal.")
    sent: list[dict] = []
    mail.send = lambda to, subject, text, html_body=None, in_reply_to=None: sent.append(
        {"to": to, "subject": subject, "text": text}) or "<id>"
    mail.fetch_since = lambda since: list(email_msgs)

    def fake_llm(purpose, system, user, schema, effort="medium", max_tokens=16000):
        store.load("costs").append({"ts": C.iso(C.now_utc()), "date_et": C.now_et().date().isoformat(),
                                    "purpose": purpose, "model": "fake", "input_tokens": 1000,
                                    "output_tokens": 200, "cost_usd": 0.01})
        if purpose == "trade_decision":
            return decision
        if purpose == "read_email":
            return email_reply
        return {"lessons": []}
    llm.ask_json = fake_llm
    inbox.llm.ask_json = fake_llm
    return sent


def tmpdir() -> Path:
    return Path(tempfile.mkdtemp(prefix="anchorline-test-"))


def at(iso_et: str) -> None:
    """Freeze the clock at a New York time, e.g. '2026-12-16T10:00'."""
    os.environ["NOW_OVERRIDE"] = datetime.fromisoformat(iso_et).replace(tzinfo=C.ET).isoformat()
