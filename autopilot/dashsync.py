#!/usr/bin/env python3
"""Pushes the application autopilot's state to the dashboard.

Reads autoapply.json (ledger), events.json (answers found by inbox.py) and applications.json (to link each sent vacancy to its record in the common pool, uid log:<id>),
then POST /api/autopilot/sync. The dashboard keeps every sent application in the common pool with the
letter that went out; the tailored CV PDFs are uploaded once, when the dashboard asks for them.
Idempotent and quiet: a dashboard that is down costs one stderr line. Run at the end of run.py and inbox.py. 
"""
import json
import os
import sys
import urllib.parse

import hirify_collect
import settings
from dashboard import request

FIELDS = ("date", "at", "score", "reason", "lang", "title", "company", "url", "source", "status", "channel",
          "detail", "letter", "subject", "answers", "country", "visa", "salary", "salary_note")


def problems():
    error = load("ai-error.json", "")
    return settings.problems() + ([f"Модель не отвечает: {error}"] if error else [])


def load(name, default):
    try:
        return settings.load_state(name, default)
    except json.JSONDecodeError:
        return default


def text(v):
    return "" if v is None else str(v)


def build():
    ledger = load("autoapply.json", {})
    records = load("applications.json", [])
    uid_by_vid = {str(r.get("vacancy_id")): f"log:{r['id']}" for r in records if r.get("vacancy_id") and r.get("id")}
    vacancies = []
    for vid, r in ledger.items():
        v = {"vid": str(vid)}
        for k in FIELDS:
            v[k] = r.get(k) if k == "score" else text(r.get(k))
        if not isinstance(v["score"], int):
            v["score"] = None
        both = r.get("letters") or {}
        v["letter_ru"], v["letter_en"] = text(both.get("ru")), text(both.get("en"))
        tg = r.get("tg_intro") or {}
        v["tg_handle"], v["tg_ru"], v["tg_en"] = text(tg.get("handle")), text(tg.get("ru")), text(tg.get("en"))
        v["app_uid"] = uid_by_vid.get(str(vid))
        vacancies.append(v)
    events = []
    for e in load("events.json", []):
        key = e.get("key") or f"{e.get('at')}|{e.get('company')}|{e.get('kind')}"
        events.append({"key": text(key)[:300], "at": text(e.get("at")), "date": text(e.get("date")),
                       "kind": text(e.get("kind")) or "other", "channel": text(e.get("channel")),
                       "company": text(e.get("company")), "summary": text(e.get("summary")),
                       "record_id": e.get("record_id"),
                       "app_uid": f"log:{e['record_id']}" if e.get("record_id") else None})
    meta = {"paused": "1" if os.path.exists(settings.state("autoapply-paused")) else "0", "mode": settings.mode(),
            "problems": "\n".join(problems())}
    try:
        q = hirify_collect.api("/me")["data"]["quota"]
        meta.update(hirify_apply=str(q["apply"]["remaining"]), hirify_reveal=str(q["reveal"]["remaining"]))
    except Exception:  # noqa: BLE001  quota is a nice-to-have
        pass
    return {"vacancies": vacancies, "events": events, "meta": meta}


def main():
    try:
        res = request("POST", "/api/autopilot/sync", build())
    except Exception as exc:  # noqa: BLE001
        print(f"dashsync: sync failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    uploaded = 0
    ledger = load("autoapply.json", {})
    kinds = (("cv", "cv"), ("letter", "letter_pdf"), ("letter_ru", "letter_pdf_ru"), ("letter_en", "letter_pdf_en"))
    for kind, key, ids in ((k, key, res.get(f"need_{k}", [])) for k, key in kinds):
        for vid in ids:
            path = (ledger.get(vid) or {}).get(key)
            if not path or not os.path.isfile(path):
                continue
            try:
                with open(path, "rb") as f:
                    request("PUT", f"/api/autopilot/vacancies/{urllib.parse.quote(vid)}/{kind}", f.read(), "application/pdf")
                uploaded += 1
            except Exception as exc:  # noqa: BLE001
                print(f"dashsync: {kind} {vid} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    # Items removed on the dashboard leave the manual queue here too; "restore" there brings them back.
    gone, changed = set(res.get("dismissed", [])), False
    for vid, r in ledger.items():
        if vid in gone and r.get("status") == "manual":
            r.update({"status": "skipped", "dismissed_from": "manual", "reason": "Убрал вручную: неактуально"})
            changed = True
        elif vid not in gone and r.get("dismissed_from"):
            r["status"] = r.pop("dismissed_from")
            changed = True
    if changed and "dismissed" in res:
        settings.save_state("autoapply.json", ledger)
    print(f"dashsync: {res.get('vacancies')} vacancies, {res.get('events')} events, {uploaded} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
