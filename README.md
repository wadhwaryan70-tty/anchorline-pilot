# Anchorline Capital — News-Driven Paper-Trading Pilot

An autonomous system that reads company news, SEC filings and Federal Reserve releases,
decides with Claude whether any of it justifies a short-term trade, places the trade in an
**Alpaca paper account** (pretend money, real prices), explains every decision in writing,
learns which sources to trust, follows instructions emailed by the investment head, and
reports every evening before the US open. Pilot window: 14–18 December 2026.

*Learning exercise. Nothing here is investment advice. Paper account only: the code
refuses any endpoint except `paper-api.alpaca.markets`.*

## How it runs

There is no server to keep alive. A GitHub Actions workflow
(`.github/workflows/pilot.yml`) runs `python -m pilot.run` every 30 minutes on weekdays
from 12:07 to 21:37 UTC (5:37 pm – 3:07 am IST, covering the pre-open report and the whole
US session), and hourly at other times so emails get answered. After each run the workflow
commits `state/` (the full record) and `docs/data.json` (the dashboard data) back to
the repository. GitHub Pages serves `docs/` as the live dashboard.

Each run works out what is due from the clock:

| When (New York time) | What happens |
|---|---|
| every run | sync trades with the broker; read and act on email; write lessons for closed trades; rebuild the dashboard |
| market open | enforce rules (time exits, size cap trims, sells ordered by email); scan the news about once an hour from 09:40 to 15:00 |
| 07:30 until the open (≈6–8 pm IST) | daily report email, once a day (a late start still sends it, up to 16:00) |
| 18 Dec after 16:05 | final pilot summary |

## The decision pipeline (`pilot/trader.py`)

1. **News in** (`pilot/news.py`): Alpaca News API (Benzinga wire, tagged with tickers), SEC
   EDGAR's live 8-K feed (mapped to tickers; the filing text is fetched so the model reads
   what the company actually said), and Federal Reserve press releases (macro, tradable via ETFs).
   Items already seen, roundups naming more than 4 tickers, held or blocked tickers, stocks
   under $5 and sources whose trust has collapsed are filtered out.
2. **Decision** (`claude-opus-5-5`, JSON schema output): the model gets the news, live
   quotes and today's move, each source's trust score, lessons from closed trades,
   Karthik's standing instructions, and progress toward the 20-trade minimum. It returns
   buys, each with a checkable thesis, the news ids it relied on, risks, conviction,
   horizon, stop and target. It also lists what it passed on and why, which becomes the
   "quiet day" explanation.
3. **Hard rules in code**, which the model cannot override:
   - long only, whole shares, and each entry is a **bracket order**, so the broker holds a
     stop-loss (default −4%) and a take-profit (default +6%) even between runs
   - any news id the model cites must exist and must mention the stock
   - position size = 6% × conviction × source-trust multiplier, capped at 85% of the 10%
     limit; winners that grow past 10% are trimmed
   - cash after every buy ≥ 15% of the portfolio, and total invested ≤ 80% (no margin, so
     the account never runs out of cash)
   - sold by 15:00 New York time on the last allowed day (the entry day counts as day 1,
     so a position never sees a 4th trading day), and everything is sold on 18 Dec so
     every trade is completed
   - no entries if trading is paused, outside 09:40–15:00 ET, after a 3% down day, or past
     9 new trades a day; on the model failing, no trade (fail safe)
4. **Record**: each trade stores its reason, risks, news headlines and links, the sources'
   trust at entry, the rules version in force, and the broker order id (`AP-<trade id>`
   in Alpaca's `client_order_id`, so every order in the paper account maps to its reason).

## Learning (`pilot/learning.py`)

When a trade closes, its return is compared with SPY over the same period. Each cited source
(e.g. `alpaca:benzinga`, `sec:8-K:2.02` for earnings 8-Ks, `sec:8-K:1.01` for contracts)
moves 30% of the way toward `0.5 + 0.5·tanh(excess / 2%)`. Trust scales position size from
0.5× to 1.5×, is shown to the model next to every headline, and a source with 3 or more
trades and trust below 0.30 is dropped. Claude also writes a one-line lesson for each
closed trade, and the latest lessons go into every later decision.

## Email (`pilot/inbox.py`)

- Only the address in `AUTHORIZED_SENDERS` (default `squad_1@pg27.mesaschool.co`) can change
  the pilot. Mail from that address that **fails** SPF/DKIM/DMARC is treated as spoofed:
  it is quarantined and Karthik is alerted.
- Claude maps the email onto a fixed list of validated settings (`pilot/rules.py`: position
  cap, cash floor, hold days, stop/target, pause, blocked/allowed tickers, sectors, entry
  window, and so on). Values out of range are rejected and explained. Anything else becomes
  a standing instruction that goes into every later decision. Emails can also order
  immediate sells.
- Every change is versioned (`state/rules_log.json`), applied from the next step of the
  same run (including selling newly blocked stocks and trimming to a new cap), and
  confirmed by a reply to Karthik.
- Email from anyone else is logged on the dashboard and in the report, and is never acted
  on or answered.

## Dashboard (`docs/index.html`)

One static page with three views (tabs, or `#owner`, `#family/F01`, `#karthik`):
- **Owner summary (Mr Anand):** value, return against the S&P 500, completed trades, and a
  one-paragraph status.
- **Family view:** one family's share (illustrative split in `config/families.json`), its
  value and gain, what its slice holds, the safety limits, and recent trades in plain words.
- **Investment head (Karthik):** every trade with its reason, news links, exit and lesson;
  open positions; every news scan (what was considered and passed on); AI cost per day;
  source trust; the conditions in force with their change log; emails; and the run log.

## Setup (about 20 minutes)

1. **Alpaca:** sign up at alpaca.markets, use the **Paper** account and generate an API key pair.
2. **Anthropic:** create an API key at console.anthropic.com (expected cost is a few dollars a day).
3. **Email:** create a dedicated Gmail account for the system, turn on 2-step verification,
   and create an *App password* (Google Account → Security → App passwords).
4. **GitHub:** push this repo (public, so Pages and Actions are free), then add the secrets:
   ```bash
   gh secret set ALPACA_API_KEY_ID
   gh secret set ALPACA_API_SECRET_KEY
   gh secret set ANTHROPIC_API_KEY
   gh secret set EMAIL_ADDRESS
   gh secret set EMAIL_APP_PASSWORD
   gh secret set SEC_USER_AGENT        # e.g. "AnchorlinePilot you@yourdomain.com" (SEC asks for a contact)
   ```
5. **Pages:** Settings → Pages → Deploy from branch → `main` / `docs`.
6. **Start it:** Actions → pilot → Run workflow (or wait for the next half hour). Check the
   run log, then open the dashboard at `https://<user>.github.io/<repo>/`.

Manual controls: run the workflow with `--report-now` or `--scan-now`. An email from Karthik's
address saying "pause trading" stops new entries; exits keep running.

## Tests

```bash
pip install -r requirements.txt
python -m unittest discover tests
```
`tests/fakes.py` replaces the broker, feeds, email and Claude with in-memory fakes, and
`tests/test_pilot.py` plays a week: pre-open report, news-driven buys with reasons, an
authorised rule change by email (cap cut to 5%, sell a stock), an unauthorised and a
spoofed email, a stop-loss exit with the trust update, the last-day sell-off and the
final summary.

## Layout

```
pilot/      run.py (scheduler entry) · trader.py · news.py · learning.py · rules.py
            inbox.py · mail.py · report.py · dashboard.py · alpaca.py · llm.py · config.py · store.py
config/     rules_default.json (starting conditions) · families.json
state/      committed after every run: trades, scans, trust, rules, inbox, costs, runs, ...
docs/       index.html + data.json (GitHub Pages dashboard)
```
