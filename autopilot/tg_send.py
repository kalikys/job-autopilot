"""Telegram messages. Optional: without TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID nothing is sent.

A message Telegram rejects (broken markup, too long) is sent again as plain text, so nothing is lost to
formatting. DRY_RUN=1 prints the calls instead of making them. python tg_send.py sends stdin.
"""
import html
import json
import re
import sys
import urllib.error
import urllib.request

import settings

LIMIT = 3900  # Telegram accepts 4096 characters per message
DRY = settings.DRY


def ready():
    return bool(settings.secret("TELEGRAM_BOT_TOKEN") and settings.secret("TELEGRAM_CHAT_ID"))


def call(method, payload, timeout=30):
    if DRY:
        print(f"[dry] {method}: {json.dumps(payload, ensure_ascii=False)[:5000]}\n")
        return {"message_id": 0} if method == "sendMessage" else True
    req = urllib.request.Request(f"https://api.telegram.org/bot{settings.secret('TELEGRAM_BOT_TOKEN')}/{method}",
                                 json.dumps(payload).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)["result"]


def chunks(text):
    while len(text) > LIMIT:
        cut = text.rfind("\n", 0, LIMIT)
        cut = cut if cut > 0 else LIMIT
        yield text[:cut]
        text = text[cut:].lstrip("\n")
    if text.strip():
        yield text


def plain(text):
    text = re.sub(r'<a href="([^"]*)">(.*?)</a>', r"\2: \1", text, flags=re.S)
    return html.unescape(re.sub(r"</?(b|i|blockquote)[^>]*>", "", text))


def send(text, reply_markup=None, reply_to=None):
    """Sends HTML, or plain text if Telegram refuses the markup. Returns the last message id (None when off)."""
    if not ready() and not DRY:
        return None
    base = {"chat_id": settings.secret("TELEGRAM_CHAT_ID"), "disable_web_page_preview": True}
    if reply_to:
        base.update(reply_to_message_id=reply_to, allow_sending_without_reply=True)
    try:
        if len(text) > LIMIT:
            raise ValueError("too long for one HTML message")
        extra = {"reply_markup": reply_markup} if reply_markup else {}
        return call("sendMessage", {**base, **extra, "text": text, "parse_mode": "HTML"})["message_id"]
    except (urllib.error.HTTPError, ValueError):
        parts, message_id = list(chunks(plain(text))), None
        for n, part in enumerate(parts):
            extra = {"reply_markup": reply_markup} if reply_markup and n == len(parts) - 1 else {}
            message_id = call("sendMessage", {**base, **extra, "text": part})["message_id"]
        return message_id


if __name__ == "__main__":
    if not ready():
        sys.exit("telegram: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")
    try:
        send(sys.stdin.read())
    except Exception as exc:  # noqa: BLE001  the URL carries the token, so it must not reach the log
        sys.exit(f"telegram send failed: {type(exc).__name__}: {getattr(exc, 'code', '')}")
