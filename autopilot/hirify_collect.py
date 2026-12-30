#!/usr/bin/env python3
"""Collects new vacancies from Hirify (hirify.me). Optional: works only with HIRIFY_API_KEY in .env.

The searches are [[hirify.searches]] in config/profile.toml: a name plus any filters of the Hirify agent API.

The collector itself is read-only: it searches and opens vacancies, and never reveals contacts or applies.
"""
import json
import os
import time
import urllib.parse
import urllib.request

import settings

API = "https://api.hirify.me/api/agent"
SEEN_FILE = settings.state("hirify-seen.json")
ARCHIVE = settings.state("vacancies")  # full text of every vacancy shown to the model, for the bot's answers
# Opening a vacancy spends the daily read allowance (1000) and model tokens; the rest waits for the next run.
MAX_READ = int(os.environ.get("HIRIFY_MAX_READ") or "40")
PAGES = int(os.environ.get("HIRIFY_PAGES") or "1")


def enabled():
    return bool(settings.secret("HIRIFY_API_KEY"))


def searches():
    """{name: filters}. A card found by several searches keeps the name of the first one."""
    conf = settings.section("hirify")
    common = {"per_page": "50", **{k: str(v) for k, v in (conf.get("common") or {}).items()}}
    return {s["name"]: {**common, **{k: str(v) for k, v in s.items() if k != "name"}} for s in conf.get("searches") or []}


def api(path, params=None, body=None, method=None):
    key = settings.secret("HIRIFY_API_KEY")
    if not key:
        raise RuntimeError("HIRIFY_API_KEY is not set")
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    # Hirify drops connections that carry the default Python-urllib User-Agent.
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json", "User-Agent": "job-autopilot/1.0"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data, headers, method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def load_seen():
    try:
        with open(SEEN_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_seen(seen):
    os.makedirs(os.path.dirname(SEEN_FILE), exist_ok=True)
    cutoff = time.time() - 60 * 86400
    seen = {k: v for k, v in seen.items() if v >= cutoff}
    with open(SEEN_FILE + ".tmp", "w") as f:
        json.dump(seen, f)
    os.replace(SEEN_FILE + ".tmp", SEEN_FILE)


def collect():
    if not enabled():
        return {"found_in_window": {}, "new": [], "left_for_next_run": 0}
    seen = load_seen()
    cards, totals = {}, {}
    for name, filters in searches().items():
        for number in range(1, PAGES + 1):
            page = api("/vacancies", {**filters, "page": str(number)})
            totals[name] = page.get("meta", {}).get("total")
            for card in page["data"]:
                if card.get("has_applied") or card.get("in_tracker") or str(card["vacancy_id"]) in seen:
                    continue
                cards.setdefault(card["vacancy_id"], {**card, "search": name})
            if len(page["data"]) < 50:
                break
    os.makedirs(ARCHIVE, exist_ok=True)
    new = []
    for vacancy_id, card in list(cards.items())[:MAX_READ]:
        full = api(f"/vacancies/{vacancy_id}")["data"]
        vacancy = {
            "id": vacancy_id,
            "source": "hirify",
            "slug": full.get("slug"),
            "search": card["search"],
            "title": full.get("title"),
            "company": full.get("company"),
            "url": (full.get("url") or "").split("?")[0],
            "grades": full.get("grades"),
            "work_format": full.get("work_format"),
            "remote_type": full.get("remote_type"),
            "regions": [r.get("name_en") for r in full.get("regions") or []],
            "cities": full.get("cities"),
            "salary": full.get("salary"),
            "english_level": full.get("english_level"),
            "employee_type": full.get("employee_type"),
            "can_apply_directly": full.get("can_apply_directly"),
            "application_instructions": full.get("application_instructions"),
            "created_at": full.get("created_at"),
            "description": full.get("description"),
        }
        with open(f"{ARCHIVE}/{vacancy_id}.json", "w") as f:
            json.dump(vacancy, f, ensure_ascii=False)
        new.append(vacancy)
        seen[str(vacancy_id)] = time.time()
    save_seen(seen)
    return {"found_in_window": totals, "new": new, "left_for_next_run": max(0, len(cards) - MAX_READ)}


if __name__ == "__main__":
    try:
        result = collect()
    except Exception as exc:  # report the source as unavailable instead of failing the whole run
        result = {"error": f"hirify unavailable: {type(exc).__name__}: {exc}"}
    print(json.dumps({"collected_at": time.strftime("%Y-%m-%d %H:%M %Z"), **result}, ensure_ascii=False, indent=1))
