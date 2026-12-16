"""The evening email to Karthik (sent before the US open, about 7 pm IST)."""
from __future__ import annotations

import html
from datetime import datetime

from . import alpaca, rules, store, trader
from . import config as C


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _since(ts: str | None) -> datetime:
    return datetime.fromisoformat(ts) if ts else datetime.fromisoformat(C.PILOT_START.isoformat() + "T00:00:00+00:00")


def build(kind: str = "daily") -> tuple[str, str, str]:
    reports = store.load("reports")
    last_ts = max((v["ts"] for v in reports.values()), default=None) if reports else None
    since = _since(None if kind == "final" else last_ts)
    now = C.now_et()
    acct = alpaca.account()
    equity, cash = _f(acct["equity"]), _f(acct["cash"])
    last_eq = _f(acct.get("last_equity")) or equity
    positions = {p["symbol"]: p for p in alpaca.positions()}
    trades = store.load("trades")

    def after(ts):
        return bool(ts) and C.parse_ts(ts) >= since

    opened = [t for t in trades if t["status"] != "cancelled" and after(t.get("created_at"))]
    closed = [t for t in trades if t["status"] == "closed" and after(t.get("closed_at"))]
    still_open = [t for t in trades if t["status"] in ("open", "pending", "closing")]
    done = trader.completed_trades()
    scans = [s for s in store.load("scans") if after(s["ts"])]
    emails = [e for e in store.load("inbox") if after(e["processed_at"])]
    changes = [c for c in store.load("rules_log") if after(c["ts"])]
    costs = [c for c in store.load("costs") if after(c["ts"])]
    cost = sum(c["cost_usd"] for c in costs)
    total_ret = (equity / C.STARTING_EQUITY - 1) * 100
    wins = [t for t in done if t.get("pnl", 0) > 0]

    L: list[str] = []
    title = "Final pilot summary" if kind == "final" else f"Daily report for {now:%a %d %b %Y}"
    L.append(f"Anchorline news-driven pilot - {title}")
    L.append(f"(covers {since.astimezone(C.IST):%d %b %H:%M} IST to now; paper money only)\n")
    L.append(f"Portfolio value: ${equity:,.2f} ({total_ret:+.2f}% since the start of $"
             f"{C.STARTING_EQUITY:,.0f}); last session {((equity / last_eq - 1) * 100):+.2f}%.")
    L.append(f"Cash: ${cash:,.2f} ({cash / equity * 100:.1f}%). Open positions: {len(still_open)}.")
    L.append(f"Completed trades: {len(done)} of the {C.TARGET_COMPLETED_TRADES} the committee needs"
             + (f"; {len(wins)} profitable, total realised P&L ${sum(t.get('pnl', 0) for t in done):,.2f}." if done else "."))
    L.append("")

    L.append("WHAT WAS BOUGHT")
    if opened:
        for t in opened:
            L.append(f"- {t['symbol']}: {t['qty']} shares at ~${t['entry_price']:.2f} "
                     f"({t.get('size_pct')}% of portfolio), sell by {t['deadline']}. "
                     f"Stop ${t['stop_price']}, target ${t['target_price']}.")
            L.append(f"  Why: {t['reason']}")
            for n in t["news"]:
                L.append(f"  News: {n['headline']} [{n['source_label']}] {n['url']}")
    else:
        L.append("- Nothing was bought.")
        reasons = []
        for s in scans:
            if s.get("no_trade_reason") and s["no_trade_reason"] not in reasons:
                reasons.append(s["no_trade_reason"])
        if not scans:
            reasons.append("The market was closed or no scan ran in this period.")
        for r in reasons[-4:]:
            L.append(f"  Why: {r}")
        passes = [p for s in scans for p in s.get("notable_passes", [])][-5:]
        for p in passes:
            L.append(f"  Passed on {p['symbol']}: {p['reason']}")
    L.append("")

    L.append("WHAT WAS SOLD")
    if closed:
        for t in closed:
            L.append(f"- {t['symbol']}: {t['ret_pct']:+.2f}% (${t['pnl']:,.2f}); S&P 500 over the same "
                     f"time {t['spy_ret_pct']:+.2f}%. Exit: {t['exit_reason']}.")
            if t.get("lesson"):
                L.append(f"  Lesson: {t['lesson']}")
    else:
        L.append("- Nothing was sold.")
    L.append("")

    L.append("EARLIER TRADES STILL OPEN")
    if still_open:
        for t in still_open:
            p = positions.get(t["symbol"])
            pl = f"{_f(p['unrealized_plpc']) * 100:+.2f}%" if p else "order pending"
            L.append(f"- {t['symbol']} bought {t['created_et_date']}: {pl}, must be sold by {t.get('deadline')}.")
    else:
        L.append("- None.")
    L.append("")

    if emails or changes:
        L.append("EMAILS AND CHANGES TO THE PILOT'S CONDITIONS")
        for e in emails:
            L.append(f"- From {e['from']}: \"{e['subject']}\" -> {e.get('action', e['status'])}")
        for c in changes:
            for a in c["applied"]:
                L.append(f"  Now in force: {a['param']} = {a['new']} (was {a['old']})")
        L.append("")

    trust = store.load("trust")
    moved = {k: v for k, v in trust.items() if v["n"]}
    if moved:
        L.append("SOURCE TRUST (learned from closed trades)")
        for k, v in sorted(moved.items(), key=lambda kv: -kv[1]["score"]):
            L.append(f"- {k}: {v['score']:.2f} (started {v['prior']:.2f}; {v['n']} trades, {v['wins']} beat the market)")
        L.append("")

    r = rules.current()
    L.append("RUNNING COST")
    L.append(f"- AI model calls in this period: ${cost:.2f} ({len(costs)} calls). Hosting, broker and "
             "email are on free tiers.")
    L.append("")
    if kind != "final":
        due = [t["symbol"] for t in still_open if t.get("deadline") == now.date().isoformat()]
        L.append("TODAY'S PLAN")
        L.append(f"- Scan news roughly every hour between {r['earliest_entry_et']} and "
                 f"{r['no_new_entries_after_et']} New York time "
                 f"({datetime.combine(now.date(), C.et_time(r['earliest_entry_et']), tzinfo=C.ET).astimezone(C.IST):%I:%M %p} to "
                 f"{datetime.combine(now.date(), C.et_time(r['no_new_entries_after_et']), tzinfo=C.ET).astimezone(C.IST):%I:%M %p} IST).")
        if due:
            L.append(f"- Must sell today by 15:00 New York time: {', '.join(due)}.")
        if r["trading_paused"]:
            L.append("- Trading is PAUSED by instruction: only exits will run.")
        L.append("")
    if C.DASHBOARD_URL:
        L.append(f"Dashboard: {C.DASHBOARD_URL}")
    L.append("Anchorline Pilot (automated). Reply to this email to change the pilot's conditions.")

    text = "\n".join(L)
    subject = (f"Anchorline pilot {'FINAL' if kind == 'final' else 'daily'} report {now:%d %b}: "
               f"${equity:,.0f} ({total_ret:+.2f}%), {len(opened)} bought, {len(closed)} sold")
    html_body = ("<div style='font-family:-apple-system,Segoe UI,Arial,sans-serif;font-size:14px;"
                 "line-height:1.5;color:#1d2433;max-width:720px'>"
                 + "".join(_html_line(x) for x in L) + "</div>")
    return subject, text, html_body


def _html_line(line: str) -> str:
    if not line:
        return "<div style='height:10px'></div>"
    esc = html.escape(line)
    import re
    esc = re.sub(r"(https?://[^\s<]+)", r"<a href='\1'>\1</a>", esc)
    if line.isupper() and len(line) > 3:
        return f"<h3 style='margin:14px 0 4px;font-size:13px;letter-spacing:.04em;color:#47506a'>{esc}</h3>"
    if line.startswith("Anchorline news-driven pilot"):
        return f"<h2 style='margin:0 0 2px;font-size:18px'>{esc}</h2>"
    return f"<div>{esc}</div>"


def send(kind: str = "daily") -> str:
    from . import mail
    subject, text, html_body = build(kind)
    to = [C.REPORT_TO] + list(rules.current().get("report_extra_recipients", []))
    mail.send(to, subject, text, html_body)
    key = C.now_et().date().isoformat() + ("-final" if kind == "final" else "")
    store.load("reports")[key] = {"ts": C.iso(C.now_utc()), "subject": subject, "kind": kind}
    return subject
