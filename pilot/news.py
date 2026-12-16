"""News and filings the system follows.

Sources (each gets its own trust score, see learning.py):
  alpaca:<provider>  - company news wire via Alpaca's News API (Benzinga), with tickers
  sec:8-K:<item>     - SEC EDGAR current 8-K filings, split by the 8-K item reported
                       (2.02 results, 1.01 material agreement, 5.02 executive change, ...)
  fed:press          - Federal Reserve press releases (macro context, tradable via ETFs)
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET_XML
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

from . import alpaca
from . import config as C

SEC_FEED = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K"
            "&company=&dateb=&owner=include&start=0&count=100&output=atom")
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
FED_FEED = "https://www.federalreserve.gov/feeds/press_all.xml"

# 8-K items that can plausibly move a stock; others (e.g. 5.07 vote results) are dropped.
SEC_ITEMS = {
    "1.01": "Entry into a material definitive agreement",
    "1.02": "Termination of a material agreement",
    "1.03": "Bankruptcy or receivership",
    "2.01": "Completion of acquisition or disposition",
    "2.02": "Results of operations (earnings)",
    "2.05": "Restructuring / exit costs",
    "2.06": "Material impairments",
    "3.01": "Delisting notice",
    "4.02": "Non-reliance on prior financials",
    "5.02": "Director / officer departure or appointment",
    "7.01": "Regulation FD disclosure",
    "8.01": "Other material events",
}

_http = requests.Session()


def _sec_get(url: str) -> requests.Response:
    r = _http.get(url, headers={"User-Agent": C.SEC_USER_AGENT, "Accept-Encoding": "gzip"}, timeout=30)
    r.raise_for_status()
    return r


def _strip_html(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def fetch_alpaca(since: datetime) -> list[dict]:
    out = []
    for n in alpaca.news(since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")):
        symbols = [s for s in n.get("symbols", []) if s.isalpha() and len(s) <= 5]
        provider = (n.get("source") or "wire").lower()
        out.append({
            "id": f"alpaca-{n['id']}",
            "source": f"alpaca:{provider}",
            "source_label": f"{provider.title()} via Alpaca News",
            "headline": n.get("headline", ""),
            "summary": _strip_html(n.get("summary") or "")[:600],
            "url": n.get("url") or "",
            "symbols": symbols,
            "published": n.get("created_at"),
            "kind": "company",
        })
    return out


_ticker_map: dict[int, str] | None = None


def _cik_to_ticker() -> dict[int, str]:
    global _ticker_map
    if _ticker_map is None:
        _ticker_map = {}
        for row in _sec_get(SEC_TICKERS).json().values():
            _ticker_map.setdefault(int(row["cik_str"]), row["ticker"].upper())
    return _ticker_map


def fetch_sec(since: datetime) -> list[dict]:
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET_XML.fromstring(_sec_get(SEC_FEED).content)
    tickers = _cik_to_ticker()
    out = []
    for e in root.findall("a:entry", ns):
        title = e.findtext("a:title", "", ns)
        m = re.search(r"8-K\S* - (.+?) \((\d{10})\)", title)
        if not m:
            continue
        updated = datetime.fromisoformat(e.findtext("a:updated", "", ns))
        if updated < since:
            continue
        ticker = tickers.get(int(m.group(2)))
        if not ticker:
            continue
        summary = _strip_html(e.findtext("a:summary", "", ns))
        items = [i for i in re.findall(r"Item (\d\.\d\d)", summary) if i in SEC_ITEMS]
        if not items:
            continue
        link = e.find("a:link", ns).get("href")
        acc = (e.findtext("a:id", "", ns).split("=")[-1]) or link
        out.append({
            "id": f"sec-{acc}",
            "source": f"sec:8-K:{items[0]}",
            "source_label": f"SEC EDGAR 8-K (Item {items[0]}: {SEC_ITEMS[items[0]]})",
            "headline": f"{m.group(1).title()} ({ticker}) filed an 8-K: "
                        + "; ".join(f"Item {i} {SEC_ITEMS[i]}" for i in items),
            "summary": "",
            "url": link,
            "symbols": [ticker],
            "published": updated.astimezone(timezone.utc).isoformat(),
            "kind": "company",
        })
    return out


def enrich_sec_text(item: dict, max_chars: int = 2500) -> None:
    """Pull the opening text of the filing (and its press-release exhibit) so the model
    reads what the company actually said, not just the item number."""
    try:
        index_html = _sec_get(item["url"]).text
        links = re.findall(r'href="(/(?:ix\?doc=/)?Archives/edgar/data/[^"]+\.htm)"', index_html)
        docs = []
        for href in links:
            href = href.replace("/ix?doc=", "")
            if "index" in href or href in docs:
                continue
            docs.append(href)
        text = ""
        for href in docs[:2]:
            text += " " + _strip_html(_sec_get("https://www.sec.gov" + href).text)
            if len(text) > max_chars:
                break
        item["summary"] = text.strip()[:max_chars]
    except Exception as exc:  # a missing filing text is not fatal
        item["summary"] = f"(filing text unavailable: {exc.__class__.__name__})"


def fetch_fed(since: datetime) -> list[dict]:
    r = _http.get(FED_FEED, timeout=30, headers={"User-Agent": C.SEC_USER_AGENT})
    r.raise_for_status()
    root = ET_XML.fromstring(r.content)
    out = []
    for it in root.iter("item"):
        try:
            pub = parsedate_to_datetime(it.findtext("pubDate", ""))
        except Exception:
            continue
        if pub < since:
            continue
        link = it.findtext("link", "")
        out.append({
            "id": f"fed-{link.rsplit('/', 1)[-1]}",
            "source": "fed:press",
            "source_label": "Federal Reserve press release",
            "headline": it.findtext("title", ""),
            "summary": _strip_html(it.findtext("description", ""))[:400],
            "url": link,
            "symbols": [],
            "published": pub.astimezone(timezone.utc).isoformat(),
            "kind": "macro",
        })
    return out


def gather(since: datetime) -> tuple[list[dict], list[str]]:
    """Return (items, errors). A failing source is reported but never stops the run."""
    items: list[dict] = []
    errors: list[str] = []
    for name, fn in (("alpaca", fetch_alpaca), ("sec", fetch_sec), ("fed", fetch_fed)):
        try:
            items.extend(fn(since))
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    return items, errors


def default_since(now: datetime, last_scan: str | None) -> datetime:
    """First scan of a day looks back 18h (overnight + pre-market news); later scans
    look back to the previous scan with a small overlap."""
    if last_scan:
        last = datetime.fromisoformat(last_scan)
        if now - last < timedelta(hours=8):
            return last - timedelta(minutes=10)
    return now - timedelta(hours=18)
