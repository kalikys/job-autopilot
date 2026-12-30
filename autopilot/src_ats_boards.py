#!/usr/bin/env python3
"""Vacancies straight from company ATS boards (Greenhouse, Lever, Ashby, SmartRecruiters).

Links on Greenhouse, Lever and Ashby hosts can be auto-applied by ats.py; SmartRecruiters links go to the
manual queue. Companies: config/companies.json, add your own, the token is the
name in the board URL (jobs.lever.co/<token>).
Each source returns vacancy dicts shaped like boards_collect.himalayas(); boards_collect keeps the
seen-list, age cut and archive. A failing company is skipped and noted in LAST_ERRORS.
"""
import concurrent.futures as cf
import html
import json
import re
import time
import urllib.parse
from datetime import datetime

import places
import settings
from boards_collect import get, text, vid

WORKERS = 6
LAST_ERRORS = []

RELOC = re.compile(r"relocat|visa sponsor|sponsor(ship)? (a |your )?visa|visa support|work permit support|"
                   r"blue card", re.I)
USA = re.compile(r"united states|\busa?\b|\bu\.s\.|new york|nyc|san francisco|bay area|seattle|austin|boston|"
                 r"chicago|los angeles|denver|washington,? d\.?c|atlanta|miami", re.I)
VISA = re.compile(r"visa sponsor|sponsor(ship)? (a |your |for )?(work )?visa|h-?1b|relocation (support|package|assistance)",
                  re.I)
REMOTE = re.compile(r"\bremote\b", re.I)
US_ONLY = re.compile(r"\b(united states|u\.s\.|usa|us[- ]based|within the us|north america|canada|americas)\b", re.I)


def _companies():
    return json.loads(settings.read("companies.json"))


def _epoch(value):
    if not value:
        return 0
    if isinstance(value, (int, float)):
        return int(value / 1000 if value > 1e11 else value)
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def title_ok(title):
    return places.title_ok(title)


def location_ok(regions, description, remote=None):
    """Remote open to the candidate; on-site at home, with relocation in wanted places, or in the USA with a visa."""
    loc = " | ".join(r for r in regions if r)
    desc = description or ""
    if places.home().search(loc):
        return True
    is_remote = bool(remote) or bool(REMOTE.search(loc))
    if is_remote and places.open_remote(loc):
        return True
    if is_remote and not re.search(r"[A-Za-z]", REMOTE.sub("", loc).replace("|", "")):
        # bare "Remote": keep only when the text opens it beyond North America
        return places.open_remote(desc) and not US_ONLY.search(loc)
    wanted = [r for r in regions if r and places.wanted().search(r) and not places.unwanted().search(r)
              and not USA.search(r)]
    if wanted and (RELOC.search(desc) or RELOC.search(loc)):
        return True
    if USA.search(loc) and VISA.search(desc):
        return True
    return False


def _run(fetch, tokens):
    out = []
    with cf.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futures = {ex.submit(fetch, t): t for t in tokens}
        for fut in cf.as_completed(futures):
            try:
                out += fut.result()
            except Exception as exc:  # noqa: BLE001  one broken board must not stop the source
                LAST_ERRORS.append(f"{fetch.__name__}:{futures[fut]}: {type(exc).__name__}: {exc}"[:200])
    return out


# ---------------------------------------------------------------- Greenhouse

def _greenhouse_board(token):
    data = get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
    out, company = [], None
    for job in data.get("jobs", []):
        title = job.get("title") or ""
        if not title_ok(title):
            continue
        regions = [(job.get("location") or {}).get("name") or ""] + [o.get("name") or "" for o in job.get("offices") or []]
        desc = text(html.unescape(job.get("content") or ""))
        if not location_ok(regions, desc):
            continue
        absolute = job.get("absolute_url") or ""
        host = (urllib.parse.urlparse(absolute).hostname or "").lower()
        url = absolute if host in ("boards.greenhouse.io", "job-boards.greenhouse.io") and "/jobs/" in absolute \
            else f"https://job-boards.greenhouse.io/{token}/jobs/{job['id']}"
        if company is None:
            try:
                company = get(f"https://boards-api.greenhouse.io/v1/boards/{token}").get("name") or token
            except Exception:  # noqa: BLE001
                company = token
        out.append({
            "id": vid("gh", f"{token}/{job['id']}"), "source": "greenhouse", "title": title, "company": company,
            "url": url.split("?")[0], "regions": [r for r in regions if r] or ["not stated"],
            "employee_type": None,
            "created_at": _epoch(job.get("first_published") or job.get("updated_at")),
            "description": desc,
        })
    return out


def greenhouse_boards():
    return _run(_greenhouse_board, _companies().get("greenhouse", []))


# ---------------------------------------------------------------- Lever

def _lever_board(token):
    jobs = get(f"https://api.lever.co/v0/postings/{token}?mode=json")
    out = []
    for job in jobs if isinstance(jobs, list) else []:
        title = job.get("text") or ""
        if not title_ok(title):
            continue
        cat = job.get("categories") or {}
        regions = [cat.get("location") or ""] + list(cat.get("allLocations") or [])
        if job.get("workplaceType"):
            regions.append(job["workplaceType"])
        parts = [job.get("descriptionPlain") or ""]
        for block in job.get("lists") or []:
            parts.append((block.get("text") or "") + "\n" + text(block.get("content") or ""))
        parts.append(job.get("additionalPlain") or "")
        desc = "\n\n".join(p for p in parts if p).strip()
        if not location_ok(regions, desc, remote=job.get("workplaceType") == "remote"):
            continue
        salary = job.get("salaryRange") or None
        out.append({
            "id": vid("lv", f"{token}/{job.get('id')}"), "source": "lever", "title": title,
            "company": token.replace("-", " ").title(), "url": job.get("hostedUrl"),
            "regions": [r for r in dict.fromkeys(regions) if r] or ["not stated"],
            "salary": {"min": salary.get("min"), "max": salary.get("max"), "currency": salary.get("currency"),
                       "period": salary.get("interval")} if salary else None,
            "employee_type": cat.get("commitment"), "created_at": _epoch(job.get("createdAt")), "description": desc,
        })
    return out


def lever_boards():
    return _run(_lever_board, _companies().get("lever", []))


# ---------------------------------------------------------------- Ashby

def _ashby_board(token):
    data = get(f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true")
    out = []
    for job in data.get("jobs", []):
        title = job.get("title") or ""
        if not title_ok(title) or job.get("isListed") is False:
            continue
        regions = [job.get("location") or ""] + [s.get("location") or "" for s in job.get("secondaryLocations") or []]
        country = (((job.get("address") or {}).get("postalAddress") or {}).get("addressCountry")) or ""
        if country:
            regions.append(country)
        if job.get("workplaceType"):
            regions.append(job["workplaceType"])
        desc = job.get("descriptionPlain") or text(job.get("descriptionHtml") or "")
        if not location_ok(regions, desc, remote=job.get("isRemote")):
            continue
        comp = (job.get("compensation") or {}).get("compensationTierSummary")
        out.append({
            "id": vid("ab", f"{token}/{job.get('id') or job.get('jobUrl')}"), "source": "ashby", "title": title,
            "company": token.replace("-", " ").title(), "url": job.get("jobUrl"),
            "regions": [r for r in dict.fromkeys(regions) if r] or ["not stated"],
            "salary": comp or None, "employee_type": job.get("employmentType"),
            "created_at": _epoch(job.get("publishedAt")), "description": desc,
        })
    return out


def ashby_boards():
    return _run(_ashby_board, _companies().get("ashby", []))


# ---------------------------------------------------------------- SmartRecruiters (collect only)

def _smartrecruiters_board(company):
    out, offset = [], 0
    while offset < 1000:
        page = get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100&offset={offset}")
        content = page.get("content") or []
        for job in content:
            title = job.get("name") or ""
            if not title_ok(title):
                continue
            loc = job.get("location") or {}
            regions = [loc.get("fullLocation") or ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)]
            if loc.get("remote"):
                regions.append("remote")
            detail = get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{job['id']}")
            sections = ((detail.get("jobAd") or {}).get("sections") or {})
            desc = "\n\n".join(text((sections.get(k) or {}).get("text") or "")
                               for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"))
            if not location_ok(regions, desc, remote=loc.get("remote")):
                continue
            out.append({
                "id": vid("sr", f"{company}/{job['id']}"), "source": "smartrecruiters", "title": title,
                "company": (job.get("company") or {}).get("name") or company,
                "url": detail.get("postingUrl") or f"https://jobs.smartrecruiters.com/{company}/{job['id']}",
                "regions": [r for r in regions if r] or ["not stated"],
                "employee_type": (job.get("typeOfEmployment") or {}).get("label"),
                "created_at": _epoch(job.get("releasedDate")), "description": desc.strip(),
            })
        offset += 100
        if offset >= (page.get("totalFound") or 0):
            break
    return out


def smartrecruiters_boards():
    return _run(_smartrecruiters_board, _companies().get("smartrecruiters", []))


SOURCES = {"greenhouse_boards": greenhouse_boards, "lever_boards": lever_boards, "ashby_boards": ashby_boards,
           "smartrecruiters_boards": smartrecruiters_boards}


if __name__ == "__main__":
    import sys
    names = sys.argv[1:] or list(SOURCES)
    for name in names:
        t0 = time.time()
        jobs = SOURCES[name]()
        print(f"{name}: {len(jobs)} in {time.time() - t0:.1f}s", file=sys.stderr)
        for j in jobs[:5]:
            print(f"  {j['company']} | {j['title']} | {'; '.join(j['regions'])[:80]} | {j['url']}", file=sys.stderr)
    if LAST_ERRORS:
        print("errors:", *LAST_ERRORS[:10], sep="\n  ", file=sys.stderr)
