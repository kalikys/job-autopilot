#!/usr/bin/env python3
"""Gmail transport for the job autopilot: SMTP to send, IMAP to read, with an app password.

Secrets in .env: GMAIL_USER (address) and GMAIL_APP_PASSWORD (16 letters from
https://myaccount.google.com/apppasswords; needs 2-step verification on). Use a separate mailbox for the
job search. find_code() reads the verification codes some ATS send by e-mail.
CLI: python3 gmail.py whoami | test-send <to> | inbox --since <iso> | code <sender-substring> [minutes]
"""
import email
import email.policy
import email.utils
import imaplib
import json
import os
import re
import smtplib
import sys
import time
from email.message import EmailMessage
from email.utils import parsedate_to_datetime

import settings

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
DRY = settings.DRY


def ready():
    return bool(settings.secret("GMAIL_USER") and settings.secret("GMAIL_APP_PASSWORD"))


def _creds():
    return settings.secret("GMAIL_USER"), settings.secret("GMAIL_APP_PASSWORD").replace(" ", "")


def address():
    return _creds()[0] if ready() else None


def send(to, subject, body_text, attachments=()):
    if not EMAIL_RE.match(to or ""):
        return {"ok": False, "error": f"bad address: {to!r}"}
    user, password = _creds()
    msg = EmailMessage()
    msg["From"] = email.utils.formataddr((settings.person().get("full_name", ""), user))
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body_text)
    for path in attachments:
        with open(path, "rb") as f:
            msg.add_attachment(f.read(), maintype="application", subtype="pdf",
                               filename=os.path.basename(path))
    if DRY:
        print(f"[dry] gmail to {to}: {subject}\n{body_text[:400]}", file=sys.stderr)
        return {"ok": True, "dry": True}
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=60) as s:
            s.starttls()
            s.login(user, password)
            s.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
    return {"ok": True, "id": msg["Message-ID"]}


def _text(msg):
    if msg.is_multipart():
        part = msg.get_body(preferencelist=("plain", "html"))
        if part is None:
            return ""
        body = part.get_content()
        ctype = part.get_content_type()
    else:
        body, ctype = msg.get_content(), msg.get_content_type()
    if ctype == "text/html":
        body = re.sub(r"<(script|style).*?</\1>", " ", body, flags=re.S | re.I)
        body = re.sub(r"<[^>]+>", " ", body)
    return re.sub(r"[ \t\r\f\v]+", " ", body).strip()


def _imap():
    user, password = _creds()
    m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=60)
    m.login(user, password)
    m.select("INBOX", readonly=True)  # never marks anything as read
    return m


def fetch_new(since_iso):
    """Inbox messages received after since_iso (UTC ISO). Oldest first."""
    since_ts = time.mktime(time.strptime(since_iso[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    day = time.strftime("%d-%b-%Y", time.gmtime(since_ts - 86400))
    m = _imap()
    out = []
    try:
        _, data = m.search(None, f'(SINCE "{day}")')
        for num in data[0].split()[-300:]:
            _, parts = m.fetch(num, "(RFC822)")
            msg = email.message_from_bytes(parts[0][1], policy=email.policy.default)
            try:
                received = parsedate_to_datetime(msg["Date"]).timestamp()
            except Exception:  # noqa: BLE001
                received = since_ts
            if received <= since_ts:
                continue
            name, addr = email.utils.parseaddr(msg.get("From", ""))
            body = _text(msg)
            out.append({"id": (msg.get("Message-ID") or f"num-{num.decode()}").strip(), "from": addr, "from_name": name,
                        "subject": str(msg.get("Subject", "")),
                        "received": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(received)),
                        "preview": body[:250], "body_text": body[:20000],
                        "conversation_id": msg.get("In-Reply-To") or msg.get("Message-ID")})
    finally:
        m.logout()
    return out


CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z0-9]{6,10})(?![A-Za-z0-9])")


def _looks_like_code(token):
    """Verification codes mix digits or letter cases ("h69EC7rn", "483920"); plain words do not."""
    has_digit = any(c.isdigit() for c in token)
    mixed = any(c.isupper() for c in token) and any(c.islower() for c in token)
    return has_digit or mixed or (token.isupper() and len(token) >= 6)


def extract_code(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    for line in lines:  # Greenhouse puts the code alone on its own line
        if CODE_RE.fullmatch(line) and _looks_like_code(line):
            return line
    for match in CODE_RE.finditer(text):
        if _looks_like_code(match.group(1)) and match.group(1).lower() not in ("10011",):
            return match.group(1)
    return None


CODE_SENDERS = {  # ATS kind -> domains its verification mails come from
    "greenhouse": ("greenhouse-mail.io", "greenhouse.io"),
    "lever": ("lever.co",),
    "ashby": ("ashbyhq.com",),
}


def find_code(sender_hint, since_ts, wait=120):
    """Waits up to `wait` seconds for a verification code from a sender containing sender_hint."""
    deadline = time.time() + wait
    since_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since_ts - 30))
    while time.time() < deadline:
        for msg in reversed(fetch_new(since_iso)):
            # only the ATS's own sending domain counts: a code in some other mail (or a page we were sent to)
            # must never be typed into a form
            m = re.search(r"@([A-Za-z0-9.-]+)>?\s*$", msg["from"].strip())
            domain = m.group(1).lower() if m else ""
            allowed = CODE_SENDERS.get(sender_hint.lower(), ())
            if not any(domain == d or domain.endswith("." + d) for d in allowed):
                continue
            code = extract_code(msg["body_text"])
            if code:
                return code
        time.sleep(10)
    return None


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if not ready():
        print("gmail: set GMAIL_USER and GMAIL_APP_PASSWORD in .env", file=sys.stderr)
        return 1
    cmd = argv[0]
    if cmd == "whoami":
        m = _imap()
        m.logout()
        print(address())
    elif cmd == "test-send" and len(argv) == 2:
        print(json.dumps(send(argv[1], "Test message", "Test message from job-autopilot.")))
    elif cmd == "inbox" and len(argv) == 3:
        print(json.dumps(fetch_new(argv[2]), ensure_ascii=False, indent=1)[:5000])
    elif cmd == "code" and len(argv) >= 2:
        print(find_code(argv[1], time.time() - 60 * int(argv[2] if len(argv) > 2 else 30), wait=1))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
