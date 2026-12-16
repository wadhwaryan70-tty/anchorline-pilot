"""One scheduled run. GitHub Actions calls this every 30 minutes on weekdays (and hourly
otherwise, for email). Each run decides what is due from the clock:

  always            sync records with the broker, read email, write lessons, rebuild dashboard
  market open       enforce rules (exits, caps, email instructions), news scan (~hourly)
  07:30-16:00 ET    send today's report if not yet sent (normally ~7:30-9:30 ET = 6-8 pm IST)
  last pilot day    after 16:05 ET, send the final summary
"""
from __future__ import annotations

import argparse
import traceback
from datetime import timedelta

from . import alpaca, dashboard, inbox, learning, mail, report, store, trader
from . import config as C


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report-now", action="store_true", help="send the daily report now")
    ap.add_argument("--scan-now", action="store_true", help="scan news now even if one ran recently")
    ap.add_argument("--no-email", action="store_true", help="skip reading the inbox")
    args = ap.parse_args()

    events: list[str] = []
    errors: list[str] = []
    did: list[str] = []
    now = C.now_et()
    today = now.date()

    def step(name, fn):
        try:
            out = fn()
            did.append(name)
            return out
        except Exception as exc:
            errors.append(f"{name}: {exc.__class__.__name__}: {exc}")
            traceback.print_exc()
            return None

    clock = step("clock", alpaca.clock) or {}
    is_open = bool(clock.get("is_open"))

    step("sync", lambda: trader.sync(events))
    step("lessons", lambda: learning.write_lessons(store.load("trades")))
    if not args.no_email and C.EMAIL_ADDRESS:
        recs = step("inbox", inbox.process) or []
        events += [f"Email from {r['from']}: {r.get('action', r['status'])}" for r in recs]

    if is_open:
        step("enforce", lambda: trader.enforce(events))
        step("scan", lambda: trader.scan(events, force=args.scan_now))
        step("sync_after", lambda: trader.sync(events))

    reports = store.load("reports")
    in_window = C.PILOT_START <= today <= C.PILOT_END
    t = now.time()
    if args.report_now or (in_window and step("calendar", lambda: trader.is_trading_day(today))
                           and today.isoformat() not in reports
                           and C.et_time("07:30") <= t < C.et_time("16:00")):
        if step("report", report.send):
            events.append("Daily report sent")
    if today >= C.PILOT_END and t >= C.et_time("16:05") and f"{C.PILOT_END.isoformat()}-final" not in reports \
            and today <= C.PILOT_END + timedelta(days=3):
        if step("final_report", lambda: report.send("final")):
            events.append("Final pilot summary sent")

    step("snapshot", snapshot)
    step("dashboard", dashboard.build)

    store.load("runs").append({"ts": C.iso(C.now_utc()), "et": now.strftime("%Y-%m-%d %H:%M"),
                               "market_open": is_open, "steps": did, "events": events, "errors": errors})
    if errors:
        alert(errors)
    store.save_all()
    print("events:", events)
    print("errors:", errors)


def snapshot() -> None:
    acct = alpaca.account()
    spy = alpaca.latest_price("SPY")
    store.load("equity").append({"ts": C.iso(C.now_utc()), "equity": float(acct["equity"]),
                                 "cash": float(acct["cash"]),
                                 "long_market_value": float(acct.get("long_market_value") or 0), "spy": spy})


def alert(errors: list[str]) -> None:
    """At most one error email per day, so a broken source can't flood Karthik's inbox."""
    meta = store.load("meta")
    key = C.now_et().date().isoformat()
    if meta.get("last_alert") == key or not C.EMAIL_ADDRESS:
        return
    meta["last_alert"] = key
    try:
        mail.send([C.REPORT_TO], "Anchorline pilot: a run hit an error",
                  "The automated pilot hit an error in one step and carried on with the others. Open "
                  "positions keep their broker-side stop-loss and take-profit orders.\n\n"
                  + "\n".join(errors[:5]) + (f"\n\nDashboard: {C.DASHBOARD_URL}" if C.DASHBOARD_URL else ""))
    except Exception:
        traceback.print_exc()


if __name__ == "__main__":
    main()
