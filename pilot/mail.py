"""Send email over SMTP and read the inbox over IMAP (works with a Gmail app password)."""
from __future__ import annotations

import email
import imaplib
import re
import smtplib
from datetime import date
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr, parsedate_to_datetime

from . import config as C


def send(to: list[str], subject: str, text: str, html_body: str | None = None,
         in_reply_to: str | None = None) -> str:
    msg = EmailMessage()
    msg["From"] = f"Anchorline Pilot <{C.EMAIL_ADDRESS}>"
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=(C.EMAIL_ADDRESS.split("@")[-1] or "localhost"))
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(text)
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    if C.DRY_RUN:
        print(f"[DRY_RUN] email to {to}: {subject}\n{text[:1500]}")
        return msg["Message-ID"]
    with smtplib.SMTP(C.SMTP_HOST, C.SMTP_PORT, timeout=60) as s:
        s.starttls()
        s.login(C.EMAIL_ADDRESS, C.EMAIL_APP_PASSWORD)
        s.send_message(msg)
    return msg["Message-ID"]


def _dec(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _body(msg: email.message.Message) -> str:
    plain, html_part = "", ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() == "multipart" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            txt = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        if part.get_content_type() == "text/plain" and not plain:
            plain = txt
        elif part.get_content_type() == "text/html" and not html_part:
            html_part = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", txt))
    return strip_quoted(plain or html_part)


def strip_quoted(text: str) -> str:
    """Drop the quoted history under a reply so an old instruction isn't read twice."""
    lines = []
    for line in text.splitlines():
        if line.startswith(">") or re.match(r"^On .+wrote:\s*$", line.strip()):
            break
        lines.append(line)
    return "\n".join(lines).strip()[:6000]


def is_authenticated(auth_results: str, from_addr: str) -> bool:
    """True when the receiving server verified that the mail really came from the sender's
    domain (DMARC, or DKIM/SPF aligned with it). Blocks spoofed 'From:' lines."""
    domain = from_addr.rsplit("@", 1)[-1].lower()
    ar = auth_results.lower()
    if re.search(rf"dmarc=pass[^;]*header\.from={re.escape(domain)}", ar):
        return True
    if re.search(rf"dkim=pass[^;]*header\.(?:i=[^;\s]*@|d=){re.escape(domain)}", ar):
        return True
    if re.search(rf"spf=pass[^;]*smtp\.mailfrom=[^;\s]*@{re.escape(domain)}", ar):
        return True
    return False


def fetch_since(since: date) -> list[dict]:
    out = []
    with imaplib.IMAP4_SSL(C.IMAP_HOST) as m:
        m.login(C.EMAIL_ADDRESS, C.EMAIL_APP_PASSWORD)
        m.select("INBOX", readonly=True)
        _, ids = m.search(None, "SINCE", since.strftime("%d-%b-%Y"))
        for num in ids[0].split()[-200:]:
            _, parts = m.fetch(num, "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if not raw:
                continue
            msg = email.message_from_bytes(raw)
            name, addr = parseaddr(_dec(msg.get("From")))
            try:
                received = parsedate_to_datetime(msg.get("Date")).isoformat()
            except Exception:
                received = ""
            out.append({
                "message_id": (msg.get("Message-ID") or f"no-id-{num.decode()}").strip(),
                "from_addr": addr.lower(),
                "from_name": name,
                "subject": _dec(msg.get("Subject")),
                "date": received,
                "body": _body(msg),
                "auth_results": " ".join(msg.get_all("Authentication-Results") or []),
            })
    return out
