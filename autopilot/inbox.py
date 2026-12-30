#!/usr/bin/env python3
"""Watches for answers to applications: Hirify recruiter messages and the Gmail inbox.

Every answer is classified by the model, which has no tools (interview / rejection / question / other),
written to events.json for the evening report, and moves the application's status in the log.
Interview invitations and recruiter questions reach Telegram at once, with a draft reply; nothing is
answered automatically. Run by main.py every 30 minutes; Hirify threads are read at most every
3 hours (the API has a daily request ceiling).
"""
import html
import json
import sys
import time

import applications
import dashsync
import gmail
import hirify_collect
import llm
import settings
from tg_send import send

DRY = settings.DRY
HIRIFY_EVERY = 3 * 3600
STATUS_BY_KIND = {"interview": "interview", "rejection": "rejected", "question": "reply", "offer": "offer"}


def hirify_messages(state):
    api = hirify_collect.api
    if not hirify_collect.enabled() or time.time() - state.get("hirify_checked", 0) < HIRIFY_EVERY:
        return []
    out, page = [], 1
    while True:
        res = api("/applications", {"source": "hirify", "per_page": "50", "page": str(page)})
        for app in res.get("data", []):
            if app.get("vacancy_archived") or (app.get("stage") or "").lower() == "rejected":
                continue
            thread = api(f"/applications/{app['application_id']}/messages").get("data", {})
            seen = set(state.setdefault("hirify_seen", {}).get(str(app["application_id"]), []))
            for m in thread.get("messages") or []:
                mid = str(m.get("id") or m.get("created_at"))
                author = str(m.get("author") or m.get("from") or m.get("sender") or "")
                if mid in seen or author.lower() in ("candidate", "me", "user", "applicant"):
                    continue
                out.append({"key": f"h:{app['application_id']}:{mid}", "channel": "hirify",
                            "company": app.get("company"), "title": app.get("title"),
                            "text": json.dumps(m, ensure_ascii=False)[:2000]})
                seen.add(mid)
            state["hirify_seen"][str(app["application_id"])] = sorted(seen)
        if page >= (res.get("meta") or {}).get("last_page", 1):
            break
        page += 1
    state["hirify_checked"] = time.time()
    return out


def mail_messages(state):
    if not gmail.ready():
        return []
    since = state.get("mail_since") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 86400))
    mails = gmail.fetch_new(since)
    seen = set(state.setdefault("mail_seen", []))
    out = []
    for m in mails:
        if m["id"] in seen:
            continue
        seen.add(m["id"])
        out.append({"key": "m:" + m["id"], "channel": "email", "from": f"{m.get('from_name')} <{m.get('from')}>",
                    "subject": m.get("subject"), "text": (m.get("body_text") or m.get("preview") or "")[:2500]})
        since = max(since, m.get("received") or since)
    state["mail_seen"] = sorted(seen)[-2000:]
    state["mail_since"] = since
    return out


def classify(messages):
    records = applications.load()
    apps = [{"id": r["id"], "company": r.get("company"), "title": r.get("title"), "channel": r.get("channel"),
             "date": r.get("date")} for r in records if r.get("status") not in ("rejected",)][-300:]
    prompt = settings.read("candidate.md") + "\n\n" + settings.prompt("inbox")
    result = []
    for i in range(0, len(messages), 12):
        result += llm.ask_json(prompt, {"messages": messages[i:i + 12], "applications": apps})
    return result


def main():
    state = settings.load_state("inbox.json", {})
    messages = []
    for fetch in (hirify_messages, mail_messages):
        try:
            messages += fetch(state)
        except Exception as exc:  # noqa: BLE001  one source down must not block the other
            print(f"{fetch.__name__} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    if not messages:
        settings.save_state("inbox.json", state)
        return
    by_key = {m["key"]: m for m in messages}
    events = settings.load_state("events.json", [])
    for item in classify(messages):
        if not item.get("related"):
            continue
        msg = by_key.get(item.get("key"), {})
        kind = item.get("kind") or "other"
        event = {"at": settings.now(), "date": time.strftime("%Y-%m-%d"), "kind": kind,
                 "channel": msg.get("channel"), "company": item.get("company") or msg.get("company"),
                 "summary": item.get("summary"), "record_id": item.get("record_id"), "key": item.get("key")}
        events.append(event)
        if item.get("record_id") and kind in STATUS_BY_KIND and not DRY:
            rec = next((r for r in applications.load() if r["id"] == item["record_id"]), None)
            new = STATUS_BY_KIND[kind]
            if rec and applications.RANK.get(new, 0) >= applications.RANK.get(rec["status"], 0):
                applications.update(rec["id"], status=new)
        if kind in ("interview", "question", "offer"):
            icon = {"interview": "🎉 Приглашение", "question": "❓ Вопрос рекрутера", "offer": "🏆 Оффер"}[kind]
            where = msg.get("from") or "hirify"
            text = (f"<b>{icon}: {html.escape(event['company'] or '?')}</b>\n{html.escape(event['summary'] or '')}\n"
                    f"Откуда: {html.escape(where)} ({html.escape(msg.get('channel') or '')})")
            if item.get("reply"):
                text += f"\n\n✍️ <b>Черновик ответа:</b>\n<blockquote expandable>{html.escape(item['reply'])}</blockquote>"
            send(text)
    settings.save_state("events.json", events[-3000:])
    settings.save_state("inbox.json", state)


if __name__ == "__main__":
    main()
    dashsync.main()
