#!/usr/bin/env python3
"""Collects new vacancies from public job boards.

Every source
is a public JSON API or RSS feed fetched with plain HTTP (no browser, no login). A vacancy is kept only
if its title matches [search] in config/profile.toml, it is at most MAX_AGE_DAYS old, and its location
rules do not exclude the candidate ([places]). The model scores the rest; this file only collects.
"""
import hashlib
import html
import json
import os
import re
import time
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime

import places
import settings

SEEN_FILE = settings.state("boards-seen.json")
ARCHIVE = settings.state("vacancies")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"
MAX_AGE_DAYS = 7
# Sources that keep a vacancy open longer than a week: the monthly HN thread, company ATS boards.
AGE_BY_SOURCE = {"hn": 35, "greenhouse_boards": 30, "lever_boards": 30, "ashby_boards": 30,
                 "smartrecruiters_boards": 30, "habr": 14, "getmatch": 21, "geekjob": 14}
# Sources whose module already filters titles and locations by the candidate's rules.
PREFILTERED = {"greenhouse_boards", "lever_boards", "ashby_boards", "smartrecruiters_boards", "remoteok", "jobicy",
               "arbeitnow", "workingnomads", "euremotejobs", "fourdayweek", "hn"}
MAX_NEW = int(os.environ.get("BOARDS_MAX_NEW") or "40")  # model tokens per run; the rest waits for the next run

def get(url, as_json=True):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, */*"})
    with urllib.request.urlopen(req, timeout=40) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    return json.loads(body) if as_json else body


def text(markup):
    markup = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", markup or "", flags=re.I)
    return re.sub(r"\n\s*\n+", "\n\n", html.unescape(re.sub(r"<[^>]+>", "", markup))).strip()


def vid(source, key):
    return f"{source}-{hashlib.sha1(key.encode()).hexdigest()[:10]}"


def himalayas():
    """Himalayas search returns roles open to the candidate's country (empty restrictions = worldwide)."""
    out, home = {}, settings.section("places")
    for query in settings.section("search").get("queries") or []:
        url = "https://himalayas.app/jobs/api/search?" + urllib.parse.urlencode(
            {"q": query, "country": home.get("country_code", ""), "sort": "recent"})
        for job in get(url).get("jobs", []):
            restrictions = job.get("locationRestrictions") or []
            if restrictions and not any(places.home().search(r) for r in restrictions):
                continue
            link = job.get("applicationLink") or job.get("guid") or ""
            out[link] = {
                "id": vid("him", link), "source": "himalayas", "title": job.get("title"),
                "company": job.get("companyName"), "url": link,
                "regions": restrictions or ["worldwide"],
                "timezones": job.get("timezoneRestrictions"),
                "salary": {"min": job.get("minSalary"), "max": job.get("maxSalary"),
                           "currency": job.get("currency"), "period": job.get("salaryPeriod")},
                "grades": job.get("seniority"), "employee_type": job.get("employmentType"),
                "created_at": int(job.get("pubDate") or 0),
                "description": text(job.get("description") or job.get("excerpt")),
            }
    return list(out.values())


def weworkremotely():
    category = settings.section("sources").get("weworkremotely_category")
    if not category:
        return []
    feed = get(f"https://weworkremotely.com/categories/{category}.rss", as_json=False)
    out = []
    for item in re.findall(r"<item>(.*?)</item>", feed, re.S):
        field = lambda name: html.unescape((re.search(rf"<{name}>(.*?)</{name}>", item, re.S) or [None, ""])[1]).strip()
        company, _, title = field("title").partition(": ")
        region = field("region")
        if region and not places.open_remote(region):
            continue
        link = field("link") or field("guid")
        out.append({
            "id": vid("wwr", link), "source": "weworkremotely", "title": title or company,
            "company": company if title else None, "url": link, "regions": [region or "not stated"],
            "employee_type": field("type"),
            "created_at": int(parsedate_to_datetime(field("pubDate")).timestamp()) if field("pubDate") else 0,
            "description": text(field("description")),
        })
    return out


def remotive():
    out, category = [], settings.section("sources").get("remotive_category")
    if not category:
        return []
    for job in get("https://remotive.com/api/remote-jobs?" + urllib.parse.urlencode({"category": category})).get("jobs", []):
        region = job.get("candidate_required_location") or ""
        if region and not places.open_remote(region):
            continue
        published = job.get("publication_date") or ""
        out.append({
            "id": vid("rem", str(job.get("id"))), "source": "remotive", "title": job.get("title"),
            "company": job.get("company_name"), "url": job.get("url"), "regions": [region or "not stated"],
            "salary": job.get("salary") or None, "employee_type": job.get("job_type"),
            "created_at": int(time.mktime(time.strptime(published[:19], "%Y-%m-%dT%H:%M:%S"))) if published else 0,
            "description": text(job.get("description")),
        })
    return out


SOURCES = {"himalayas": himalayas, "weworkremotely": weworkremotely, "remotive": remotive}
# Aggregators + HN, company ATS boards, Russian-speaking sites. They import helpers
# from this module, so they are loaded lazily in all_sources() to avoid a circular import.
EXTRA_MODULES = ("src_aggregators", "src_ats_boards", "src_local")


def all_sources():
    sources = dict(SOURCES)
    for module in EXTRA_MODULES:
        try:
            sources.update(__import__(module).SOURCES)
        except ImportError:
            pass
    disabled = settings.section("sources").get("disabled") or []
    return {k: v for k, v in sources.items() if k not in disabled}


# Company ATS boards first: the autopilot can apply there by itself.
AUTO_APPLY_FIRST = ("greenhouse_boards", "lever_boards", "ashby_boards", "fourdayweek", "hn")


def same_job_key(job):
    """One vacancy posted on several boards: same company and title."""
    norm = lambda t: re.sub(r"[^a-z0-9а-я]+", " ", (t or "").lower()).strip()
    return f"{norm(job.get('company'))}|{norm(job.get('title'))}"


def load_seen():
    try:
        with open(SEEN_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def collect():
    seen, found, errors, fresh = load_seen(), {}, {}, {}
    seen_keys = set()
    for name, fetch in all_sources().items():
        try:
            jobs = fetch()
        except Exception as exc:  # one broken board must not stop the others
            errors[name] = f"{type(exc).__name__}: {exc}"[:200]
            continue
        cutoff = time.time() - AGE_BY_SOURCE.get(name, MAX_AGE_DAYS) * 86400
        kept = [j for j in jobs if j["title"] and j["id"] not in seen and (j.get("created_at") or 0) >= cutoff
                and (name in PREFILTERED or places.title_ok(j["title"]))]
        found[name] = len(kept)
        for job in kept:
            key = same_job_key(job)
            if key in seen_keys:
                seen[job["id"]] = time.time()  # the same vacancy from another board: skip it for good
                continue
            seen_keys.add(key)
            fresh.setdefault(job["id"], job)
    os.makedirs(ARCHIVE, exist_ok=True)
    jobs = sorted(fresh.values(), key=lambda j: (j["source"] not in AUTO_APPLY_FIRST, -j["created_at"]))
    new = []
    for job in jobs[:MAX_NEW]:
        job["description"] = (job["description"] or "")[:9000]
        job["can_apply_directly"] = False
        job["created_at"] = time.strftime("%Y-%m-%d", time.localtime(job["created_at"]))
        with open(f"{ARCHIVE}/{job['id']}.json", "w") as f:
            json.dump(job, f, ensure_ascii=False)
        new.append(job)
        seen[job["id"]] = time.time()
    seen = {k: v for k, v in seen.items() if v >= time.time() - 60 * 86400}
    os.makedirs(os.path.dirname(SEEN_FILE), exist_ok=True)
    with open(SEEN_FILE + ".tmp", "w") as f:
        json.dump(seen, f)
    os.replace(SEEN_FILE + ".tmp", SEEN_FILE)
    return {"found_in_window": found, "new": new, "left_for_next_run": max(0, len(jobs) - MAX_NEW),
            **({"errors": errors} if errors else {})}


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=1))
