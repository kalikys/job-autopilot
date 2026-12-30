#!/usr/bin/env python3
"""Application log: what was sent, where, and what came back.

state/applications.json holds one record per application. Records come from the
autopilot, from the bot (/add) and from Hirify. followups.py reads it to remind about silent applications and to send the
weekly count. 
"""
import json
import os
import re
import time
import uuid

import dashboard
import settings

LOG = settings.state("applications.json")
STATUS = {"sent": "ждём ответа", "reply": "ответили", "interview": "интервью", "offer": "оффер",
          "rejected": "отказ", "silent": "без ответа"}
OPEN = ("sent", "reply", "interview")

# The dashboard is the main view; this log mirrors into it.
# Only what the autopilot itself creates or changes is sent, so edits made in the web UI are never overwritten.
DASH_STATUS = {"sent": "sent", "reply": "replied", "interview": "interview", "offer": "offer",
               "rejected": "rejected", "silent": "silent"}


def _platform(record):
    c = (record.get("channel") or "").lower()
    for key, slug in (("hirify", "hirify"), ("linkedin", "linkedin"), ("himalayas", "himalayas"),
                      ("weworkremotely", "weworkremotely"), ("remotive", "remotive"), ("email", "email"),
                      ("рекрутер", "recruiter"), ("сайт", "company-site")):
        if key in c:
            return slug
    return record.get("source") or record.get("channel") or None


def mirror(record, status_changed=False):
    """Best effort: the dashboard being down must never break the bot."""
    body = {"company": record["company"], "title": record["title"], "url": record.get("url") or "",
            "platform": _platform(record), "status": DASH_STATUS.get(record["status"], "sent"),
            "applied_at": record["date"], "notes": record.get("note") or "", "uid": f"log:{record['id']}"}
    if str(record.get("vacancy_id") or "").isdigit():
        body["vacancy_id"] = str(record["vacancy_id"])
    try:
        app = dashboard.request("POST", "/api/jobs/applications", body)  # same uid -> returns the existing application
        if status_changed and app["status"] != body["status"]:
            dashboard.request("PATCH", f"/api/jobs/applications/{app['id']}", {"status": body["status"], "note": "из автопилота"})
    except Exception as e:
        print(f"applications: dashboard mirror failed: {e}")


def load():
    try:
        with open(LOG) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def save(records):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG + ".tmp", "w") as f:
        json.dump(records, f, ensure_ascii=False, indent=1)
    os.replace(LOG + ".tmp", LOG)


def add(company, title, channel, url=None, vacancy_id=None, source=None, date=None, status="sent", note=None):
    records = load()
    if vacancy_id and any(r.get("vacancy_id") == vacancy_id for r in records):
        return None  # pressing the button twice must not count two applications
    record = {"id": uuid.uuid4().hex[:8], "date": date or time.strftime("%Y-%m-%d"), "company": company,
              "title": title, "channel": channel, "url": url, "vacancy_id": vacancy_id, "source": source,
              "status": status, "note": note, "reminded": []}
    save(records + [record])
    mirror(record)
    return record


def update(record_id, **fields):
    records = load()
    for record in records:
        if record["id"] == record_id:
            changed = "status" in fields and fields["status"] != record["status"]
            record.update(fields)
            save(records)
            if changed:
                mirror(record, status_changed=True)
            return record
    return None


def days_since(record):
    return (time.time() - time.mktime(time.strptime(record["date"], "%Y-%m-%d"))) / 86400


def this_week(records):
    return [r for r in records if days_since(r) < 7]


def due_followups(records):
    """Open applications without an answer: remind after 7 days, again after 14."""
    due = []
    for r in records:
        if r["status"] != "sent":
            continue
        if "автопилот" in (r.get("channel") or ""):
            continue  # dozens a day: report.py summarises them instead of one reminder each
        age = days_since(r)
        for mark in (7, 14):
            if age >= mark and mark not in r["reminded"]:
                due.append((r, mark))
                break
    return due


HIRIFY_STAGE = {"applied": "sent", "rejected": "rejected", "declined": "rejected", "interview": "interview",
                "offer": "offer", "replied": "reply", "viewed": "sent"}
RANK = {"sent": 0, "silent": 0, "reply": 1, "interview": 2, "rejected": 3, "offer": 3}


def sync_hirify(api):
    """Adds Hirify applications (its own and tracker entries) to the log and follows their stage.

    Returns (company, title, old status, new status) for every change, so the caller can report it.
    A status set by hand is replaced only by a later stage (interview over reply, and so on).
    """
    records, changes, mirrored = load(), [], []
    by_url = {r["url"]: r for r in records if r.get("url")}
    for item in api("/applications").get("data", []):
        stage = (item.get("stage") or "").lower()
        status = next((s for key, s in HIRIFY_STAGE.items() if key in stage), "sent")
        if item.get("vacancy_archived") and status == "sent":
            status = "silent"  # the vacancy is gone; reminding about it makes no sense
        record = by_url.get(item.get("url"))
        if record is None:
            records.append({"id": uuid.uuid4().hex[:8], "date": item.get("date_applied") or time.strftime("%Y-%m-%d"),
                            "company": item.get("company") or "компания не указана", "title": item.get("title") or "?",
                            "channel": "hirify" if item.get("source") == "hirify" else "трекер hirify",
                            "url": item.get("url"), "vacancy_id": (item.get("vacancy_slug") or "").split("-")[0] or None,
                            "source": "hirify", "status": status, "note": None, "reminded": [],
                            "hirify_stage": item.get("stage")})
            changes.append((records[-1]["company"], records[-1]["title"], None, status))
            mirrored.append((records[-1], False))
        elif item.get("stage") != record.get("hirify_stage"):
            record["hirify_stage"] = item.get("stage")
            if RANK.get(status, 0) > RANK.get(record["status"], 0):
                changes.append((record["company"], record["title"], record["status"], status))
                record["status"] = status
                mirrored.append((record, True))
    save(records)
    for record, status_changed in mirrored:
        mirror(record, status_changed)
    return changes


def parse_add(text):
    """'/add Volvo — Logistics Engineer — LinkedIn' -> (company, title, channel)."""
    parts = [p.strip() for p in re.split(r"\s+[—–-]\s+|\s*\|\s*", text) if p.strip()]
    if len(parts) < 2:
        return None
    return parts[0], parts[1], parts[2] if len(parts) > 2 else "не указан"


def render(records, only_open=False):
    lines = []
    for r in sorted(records, key=lambda r: r["date"], reverse=True):
        if only_open and r["status"] not in OPEN:
            continue
        title = f"{r['company']} — {r['title']}"
        lines.append(f"{r['date'][5:]} · {title} · {r['channel']} · {STATUS.get(r['status'], r['status'])}")
    return "\n".join(lines)
