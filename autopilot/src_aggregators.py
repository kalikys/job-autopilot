#!/usr/bin/env python3
"""More public job boards for the job autopilot: remote-job aggregators and Hacker News "Who is hiring".

Each function fetches one source with plain HTTP (no browser, no login) and returns vacancy dicts in the
shape of boards_collect.himalayas(). Only what the source API filters itself (category, tag, keyword)
is applied here; boards_collect does the title, location and age filtering, the seen-list and the archive.
`url` is the employer's apply link when the source gives one, so Greenhouse / Lever / Ashby forms reach
the auto-apply path; otherwise the board page. A failing source raises; boards_collect records the error.
"""
import html
import re
import time
import urllib.parse

import places
import settings
from boards_collect import get, text, vid

DAY = 86400


def _iso(value):
    """'2026-10-19T11:47:56+00:00' / '...Z' / '...-04:00' -> epoch seconds (0 when unknown)."""
    if not value:
        return 0
    value = str(value).strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?", value)
    if not m:
        return 0
    base = time.mktime(time.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S")) - time.timezone
    tz = m.group(3) or "Z"
    if tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        hours, minutes = int(tz[1:3]), int(tz[-2:])
        base -= sign * (hours * 3600 + minutes * 60)
    return int(base)


def _money(lo, hi, currency=None, period=None):
    try:
        lo, hi = int(float(lo or 0)), int(float(hi or 0))
    except (TypeError, ValueError):
        return None
    if not lo and not hi:
        return None
    return {"min": lo or None, "max": hi or None, "currency": currency, "period": period}


# ---------------------------------------------------------------- RemoteOK

def remoteok():
    """https://remoteok.com/api?tag=...: first element is the legal notice. Attribution kept in the text.

    The tag is loose (it also brings full-stack roles); boards_collect's title filter does the rest.
    """
    out, tag = [], settings.section("sources").get("remoteok_tag")
    if not tag:
        return []
    for job in get("https://remoteok.com/api?" + urllib.parse.urlencode({"tag": tag})):
        if not isinstance(job, dict) or not job.get("position"):
            continue
        board = job.get("url") or f"https://remoteok.com/remote-jobs/{job.get('slug') or job.get('id')}"
        apply = job.get("apply_url") or board
        out.append({
            "id": vid("rok", str(job.get("id") or board)), "source": "remoteok", "title": job["position"],
            "company": job.get("company"), "url": apply,
            "regions": [job.get("location") or "not stated"],
            "salary": _money(job.get("salary_min"), job.get("salary_max"), "USD", "year"),
            "employee_type": None,
            "created_at": int(job.get("epoch") or 0) or _iso(job.get("date")),
            "description": text(job.get("description") or "") + f"\n\nvia RemoteOK {board}",
        })
    return out


# ---------------------------------------------------------------- Jobicy

def jobicy():
    """https://jobicy.com/api/v2/remote-jobs, one call per tag ([sources] jobicy_tags)."""
    out = {}
    for tag in settings.section("sources").get("jobicy_tags") or []:
        data = get("https://jobicy.com/api/v2/remote-jobs?" + urllib.parse.urlencode({"count": 50, "tag": tag}))
        for job in data.get("jobs") or []:
            key = str(job.get("id") or job.get("url"))
            if key in out:
                continue
            out[key] = {
                "id": vid("jcy", key), "source": "jobicy", "title": html.unescape(job.get("jobTitle") or ""),
                "company": job.get("companyName"), "url": job.get("url"),
                "regions": [job.get("jobGeo") or "not stated"],
                "salary": _money(job.get("salaryMin"), job.get("salaryMax"), job.get("salaryCurrency"),
                                 job.get("salaryPeriod")),
                "employee_type": ", ".join(job.get("jobType") or []) or None,
                "created_at": _iso(job.get("pubDate")),
                "description": text(job.get("jobDescription") or job.get("jobExcerpt") or ""),
            }
    return list(out.values())


# ---------------------------------------------------------------- Arbeitnow

VISA_HINT = re.compile(r"visa|relocat|sponsor", re.I)


def arbeitnow(pages=3):
    """https://www.arbeitnow.com/api/job-board-api (mostly Germany). Kept: remote, or visa/relocation offered."""
    out = []
    url = "https://www.arbeitnow.com/api/job-board-api"
    for _ in range(pages):
        data = get(url)
        for job in data.get("data") or []:
            tags = " ".join(job.get("tags") or [])
            desc = text(job.get("description") or "")
            if not (job.get("remote") or job.get("visa_sponsorship") or VISA_HINT.search(tags)
                    or VISA_HINT.search(desc[:3000])):
                continue
            regions = [job.get("location") or "not stated"]
            if job.get("remote"):
                regions.append("remote")
            out.append({
                "id": vid("abn", job.get("slug") or job.get("url")), "source": "arbeitnow",
                "title": job.get("title"), "company": job.get("company_name"), "url": job.get("url"),
                "regions": regions, "salary": None,
                "employee_type": ", ".join(job.get("job_types") or []) or None,
                "created_at": int(job.get("created_at") or 0),
                "description": desc + ("\n\nVisa sponsorship offered." if job.get("visa_sponsorship") else ""),
            })
        url = (data.get("links") or {}).get("next")
        if not url:
            break
    return out


# ---------------------------------------------------------------- Working Nomads

def workingnomads():
    """https://www.workingnomads.com/api/exposed_jobs/ (latest jobs, all categories in one call)."""
    out, categories = [], {c.lower() for c in settings.section("sources").get("workingnomads_categories") or []}
    if not categories:
        return []
    for job in get("https://www.workingnomads.com/api/exposed_jobs/"):
        if (job.get("category_name") or "").lower() not in categories:
            continue
        out.append({
            "id": vid("wn", job.get("url") or job.get("title")), "source": "workingnomads", "title": job.get("title"),
            "company": job.get("company_name"), "url": job.get("url"),
            "regions": [job.get("location") or "not stated"], "salary": None, "employee_type": None,
            "created_at": _iso(job.get("pub_date")),
            "description": text(job.get("description") or "") + (f"\n\nTags: {job['tags']}" if job.get("tags") else ""),
        })
    return out


# ---------------------------------------------------------------- EU Remote Jobs (WP Job Manager listing endpoint)

# A listing is <li id="job_listing-N" ...>; its inner meta <li>s ("job_listing-date") must not end it.
EUR_ITEM = re.compile(r'<li id="job_listing-\d+"[^>]*data-title="([^"]*)"[^>]*data-href="([^"]*)"[^>]*>'
                      r'(.*?)</li>\s*(?=<li id="job_listing-\d+"|$)', re.S)
POSTED = re.compile(r"Posted\s+(\d+)\s+(minute|hour|day|week|month)s?\s+ago", re.I)


def _posted(fragment, now=None):
    now = now or time.time()
    m = POSTED.search(fragment)
    if not m:
        return int(now)
    n, unit = int(m.group(1)), m.group(2).lower()
    seconds = {"minute": 60, "hour": 3600, "day": DAY, "week": 7 * DAY, "month": 30 * DAY}[unit]
    return int(now - n * seconds)


def parse_euremotejobs(markup, now=None):
    out = []
    for title_attr, href, body in EUR_ITEM.findall(markup):
        title = text((re.search(r'class="job_listing-title">(.*?)</h3>', body, re.S) or [None, title_attr])[1])
        company = text((re.search(r"<strong>(.*?)</strong>", body, re.S) or [None, ""])[1]) or None
        location = text((re.search(r'class="google_map_link"[^>]*>(.*?)</a>', body, re.S) or [None, ""])[1])
        regions = [r.strip() for r in location.split(",") if r.strip()] or ["Europe"]
        types = ", ".join(text(t) for t in re.findall(r'class="job_listing-type[^"]*">(.*?)</li>', body, re.S)) or None
        out.append({
            "id": vid("eur", href), "source": "euremotejobs", "title": title, "company": company, "url": href,
            "regions": regions, "salary": None, "employee_type": types, "created_at": _posted(body, now),
            # Replaced by the page text in euremotejobs(); stays only when the page could not be fetched,
            # and the scoring prompt caps such a stub at 2 (2026-11-10: stubs were scored 3-4 by title alone).
            "description": f"NO JOB TEXT, title only: {html.unescape(title_attr)}. Location: {location or 'Europe'}. "
                           f"Type: {types or 'n/a'}. Board: {href}",
        })
    return out


EUR_DESC = re.compile(r'class="job_listing-description[^"]*"[^>]*>(.*?)(?:<div class="job_application|Tagged as:)',
                      re.S)
EUR_APPLY = re.compile(r'<a\b[^>]*class="application_button_link[^"]*"[^>]*>')


def parse_euremotejobs_page(markup):
    """Job page -> (description text or "", employer apply link or None)."""
    m = EUR_DESC.search(markup)
    desc = text(m.group(1)) if m else ""
    apply = None
    a = EUR_APPLY.search(markup)
    href = re.search(r'href="([^"]+)"', a.group(0)) if a else None
    if href and href.group(1).startswith("http"):
        apply = html.unescape(href.group(1))
    return desc, apply


def euremotejobs(details=60):
    """euremotejobs.com: its RSS job feed is closed (401), the public listing endpoint is not.

    The listing has no job text, so each vacancy not yet seen gets its page fetched (up to `details` per run):
    the full description goes to the model and the employer's apply link (Ashby, Greenhouse…) becomes `url`.
    """
    from boards_collect import load_seen
    out = {}
    for keywords in settings.section("search").get("queries") or []:
        url = "https://euremotejobs.com/jm-ajax/get_listings/?" + urllib.parse.urlencode(
            {"search_keywords": keywords, "per_page": 30, "orderby": "date", "order": "DESC"})
        for job in parse_euremotejobs(get(url).get("html") or ""):
            out.setdefault(job["id"], job)
    seen = load_seen()
    fetched = 0
    for job in out.values():
        if job["id"] in seen or fetched >= details:
            continue
        fetched += 1
        add_euremotejobs_page(job)
        time.sleep(0.3)
    return list(out.values())


def add_euremotejobs_page(job):
    """Puts the page text and apply link into a vacancy from the listing. Returns True when the text was found."""
    board = job["url"]
    try:
        desc, apply = parse_euremotejobs_page(get(board, as_json=False))
    except Exception:  # noqa: BLE001  the stub stays and is scored low
        return False
    if not desc:
        return False
    regions = ", ".join(job.get("regions") or [])
    job["description"] = f"{desc}\n\nLocation: {regions}. Type: {job.get('employee_type') or 'n/a'}. Board: {board}"
    if apply:
        job["url"] = apply
    return True


# ---------------------------------------------------------------- 4 Day Week

def fourdayweek(details=10):
    """4dayweek.io, one category; the detail call (description, employer apply_url) only for remote roles."""
    out, category = [], settings.section("sources").get("fourdayweek_category")
    if not category:
        return []
    jobs = get("https://4dayweek.io/api/jobs?" + urllib.parse.urlencode({"category": category})).get("jobs") or []
    remote = [j for j in jobs if (j.get("work_arrangement") or "") == "remote" and not j.get("is_expired")]
    for job in remote[:details]:
        slug = job.get("slug")
        if not slug:
            continue
        full = get(f"https://4dayweek.io/api/jobs/{slug}").get("job") or {}
        locations = full.get("locations") or job.get("locations") or []
        regions = [", ".join(filter(None, (l.get("country"), l.get("continent")))) for l in locations] or \
                  [full.get("location_raw") or "remote"]
        out.append({
            "id": vid("4dw", slug), "source": "fourdayweek", "title": full.get("title") or job.get("title"),
            "company": full.get("company_name") or job.get("company_name"),
            "url": full.get("apply_url") or f"https://4dayweek.io/job/{slug}",
            "regions": regions,
            "salary": _money((full.get("salary_lower") or 0) / 100 if full.get("salary_lower") else 0,
                             (full.get("salary_upper") or 0) / 100 if full.get("salary_upper") else 0,
                             full.get("salary_currency"), full.get("salary_period")),
            "employee_type": full.get("schedule_type") or job.get("schedule_type"),
            "created_at": int(full.get("posted") or job.get("posted") or 0),
            "description": text(full.get("description_html") or full.get("description") or "")
                           + f"\n\nSchedule: 4-day week. Board: https://4dayweek.io/job/{slug}",
        })
    return out


# ---------------------------------------------------------------- Hacker News "Who is hiring?"

HN_REMOTE = re.compile(r"\bremote\b|relocat|visa", re.I)
HN_LINK = re.compile(r'href="([^"]+)"')
# The role must be in the header line, and the post must be open to the candidate's places or offer relocation,
# and not be US/Canada-only: otherwise nearly everything that gets through is US-only.
HN_US_ONLY = re.compile(r"\bus[- ]?(only|based|residents?|citizens?|time ?zones?)\b|\bu\.s\.? only|usa only|"
                        r"north america|us ?(/|and|&) ?canada|must be (located|based) in the (us|united states)", re.I)


def parse_hn_comment(comment):
    """One top-level comment -> vacancy dict or None."""
    raw = comment.get("text") or ""
    if not raw or comment.get("author") in (None, "[deleted]"):
        return None
    body = text(raw.replace("<p>", "\n<p>"))  # HN separates paragraphs with a bare <p>
    role = places.titles()
    if not (role.search(body) and HN_REMOTE.search(body)):
        return None
    # HN opens paragraphs with <p> and never closes them: the header line is what precedes the first <p>.
    first = text(re.split(r"<p>", raw, maxsplit=1)[0]).replace("\n", " ").strip()[:200]
    if not role.search(first) or not (places.open_remote(body) or VISA.search(body)):
        return None
    if HN_US_ONLY.search(body) and not re.search(r"europe|emea|worldwide|anywhere|relocat|visa", first, re.I):
        return None
    parts = [p.strip() for p in re.split(r"\s*\|\s*", first) if p.strip()]
    company = parts[0] if parts else None
    if company and len(company) > 60:
        company = company[:60]
    links = [html.unescape(l) for l in HN_LINK.findall(raw)]
    links = [l for l in links if l.startswith("http") and "news.ycombinator.com" not in l]
    hn_url = f"https://news.ycombinator.com/item?id={comment.get('id')}"
    regions = [p for p in parts[1:] if re.search(r"remote|onsite|hybrid|europe|emea|worldwide|anywhere|global|"
                                                  r"usa?\b|uk\b|relocat|visa|[A-Z][a-z]+, ?[A-Z]{2}", p, re.I)]
    return {
        "id": vid("hn", str(comment.get("id"))), "source": "hn", "title": first or "HN job post",
        "company": company, "url": links[0] if links else hn_url,
        "regions": regions or ["not stated"], "salary": None, "employee_type": None,
        "created_at": int(comment.get("created_at_i") or 0),
        "description": body[:9000] + f"\n\nHacker News: {hn_url}",
    }


def hn():
    """Latest 'Ask HN: Who is hiring?' thread (user whoishiring), top-level comments only."""
    stories = get("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=10")
    story = next((h for h in stories.get("hits") or [] if "who is hiring" in (h.get("title") or "").lower()), None)
    if not story:
        raise RuntimeError("no 'Who is hiring?' story found")
    item = get(f"https://hn.algolia.com/api/v1/items/{story['objectID']}")
    out = []
    for comment in item.get("children") or []:
        job = parse_hn_comment(comment)
        if job:
            out.append(job)
    return out


# ---------------------------------------------------------------- location rule
# On-site / relocation: anywhere outside [places] unwanted; the USA only with visa or relocation support.
# Remote stays unless it is limited to unwanted regions.

US_WORDS = re.compile(r"\b(usa|u\.s\.a?|united states|us only|new york|nyc|san francisco|bay area|seattle|boston|"
                      r"austin|chicago|los angeles|denver|atlanta|miami)\b", re.I)
US_STATE = re.compile(r"\b[A-Z][a-z]+, (?:CA|NY|TX|WA|MA|IL|CO|GA|FL|VA|NC|OR)\b")  # "Austin, TX"
VISA = re.compile(r"visa|relocat|sponsor", re.I)
REMOTE_ONLY_BOARDS = {"remoteok", "jobicy", "workingnomads", "euremotejobs"}


def location_ok(job):
    regions = " ; ".join(job.get("regions") or [])
    head = f"{job.get('title') or ''} ; {regions}"
    remote = job.get("source") in REMOTE_ONLY_BOARDS or re.search(r"\bremote\b", head, re.I)
    if remote:
        if places.unwanted().search(regions) and not places.open_remote(regions):
            return False  # remote, but only from excluded regions
        return True
    if places.unwanted().search(head) and not places.open_remote(regions):
        return False  # on-site only in unwanted places (a home or "Europe" location keeps it)
    if (US_WORDS.search(head) or US_STATE.search(head)) and not places.open_remote(regions):
        return bool(VISA.search(job.get("description") or ""))
    return True


def _rule(fetch):
    def wrapped():
        return [job for job in fetch() if location_ok(job)]
    wrapped.__name__, wrapped.__doc__ = fetch.__name__, fetch.__doc__
    return wrapped


SOURCES = {name: _rule(fn) for name, fn in {
    "remoteok": remoteok, "jobicy": jobicy, "arbeitnow": arbeitnow, "workingnomads": workingnomads,
    "euremotejobs": euremotejobs, "fourdayweek": fourdayweek, "hn": hn}.items()}


if __name__ == "__main__":
    import json
    import sys
    names = sys.argv[1:] or list(SOURCES)
    for name in names:
        jobs = SOURCES[name]()
        print(name, len(jobs))
        if jobs:
            print(json.dumps({k: (v[:200] if isinstance(v, str) else v) for k, v in jobs[0].items()}, ensure_ascii=False))
