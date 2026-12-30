#!/usr/bin/env python3
"""Russian-speaking job sources: Habr Career, getmatch, GeekJob.

Contract (wired in by boards_collect.py): SOURCES = {name: fn}; fn() returns vacancy dicts shaped like
boards_collect.himalayas(): id, source, title, company, url, regions, salary, employee_type, created_at
(epoch), description.

Candidate rules applied here, before the model sees anything:
- Ruble pay below [search] min_rub a month is dropped.
- A Russian-market vacancy is kept when it is remote, open from abroad or relocates to a wanted place.
- Companies from [search] skip_companies are dropped.
Detail pages: at most DETAIL_LIMIT per source per run, one request per second, 30 s timeouts.
"""
import hashlib
import html
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime

import places
import settings

# Own copies of boards_collect's helpers: boards_collect imports this module, so importing from it here
# would be circular. Behaviour matches boards_collect.get/text/vid.
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"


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

DETAIL_LIMIT = 25
PAUSE = 1.0
TIMEOUT = 30

ABROAD = re.compile(r"из любой (?:точки|страны)|любой точки мира|весь мир|за рубежом|за границ|не из рф|вне рф|"
                    r"релокац|relocat|worldwide|anywhere|europe|европ|"
                    r"\busd\b|\beur\b|\$|€", re.I)
def reloc_ok(place_text):
    """Relocation destination allowed? An unknown destination counts as allowed; the model reads the text.

    An unwanted place loses only to a named wanted one ("Cyprus or UAE").
    """
    place_text = place_text or ""
    if places.unwanted().search(place_text):
        return bool(places.wanted().search(place_text) or places.home().search(place_text))
    return True



ATS_LINK = re.compile(r"https://(?:job-boards(?:\.eu)?|boards(?:\.eu)?)\.greenhouse\.io/[A-Za-z0-9_-]+/jobs/\d+|"
                      r"https://jobs(?:\.eu)?\.lever\.co/[A-Za-z0-9_.-]+/[0-9a-f-]{36}|"
                      r"https://jobs\.ashbyhq\.com/[A-Za-z0-9_.%-]+/[0-9a-f-]{36}")


# ---------------------------------------------------------------- helpers

def fetch(url, ua=UA, accept="text/html,application/json;q=0.9,*/*;q=0.8"):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": accept,
                                               "Accept-Language": "ru,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def ld_job(page):
    """The JobPosting JSON-LD block of a page, or {}."""
    for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return {}


def epoch(value):
    if not value:
        return int(time.time())
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
    except ValueError:
        return int(time.time())


def ats_link(page):
    match = ATS_LINK.search(page or "")
    return match.group(0) if match else None


def rub_only(salary):
    """True when the only stated salary is in rubles."""
    cur = (salary or {}).get("currency") or ""
    return bool(cur) and cur.lower() in ("rub", "rur", "₽", "руб")


def rub_too_low(salary):
    """True when the salary is in rubles and even its top is under [search] min_rub a month."""
    if not rub_only(salary):
        return False
    top = max([x for x in ((salary or {}).get("min"), (salary or {}).get("max")) if isinstance(x, (int, float))] or [0])
    return 0 < top < (settings.section("search").get("min_rub") or 0)


def keep_ru(title, company, salary, abroad_hint, text_blob="", remote_ru=False):
    """Common filter for the Russian-speaking sources. Returns (keep, reason).
    remote_ru: remote work at a Russian company; kept, the criteria prompt decides."""
    if not places.title_ok(title):
        return False, "title"
    if places.skip_companies().search(company or ""):
        return False, "company"
    if rub_too_low(salary):
        return False, "rub"
    if rub_only(salary) and not (remote_ru or abroad_hint or ABROAD.search(text_blob or "")):
        return False, "rub"
    has_foreign_pay = (salary or {}).get("currency") and not rub_only(salary)
    blob = text_blob or ""
    relocation = re.search(r"релокац|relocat|переезд", blob, re.I)
    if relocation and not reloc_ok(blob[max(0, relocation.start() - 300):relocation.end() + 300]):
        return False, "relocation-destination"
    if has_foreign_pay or abroad_hint or ABROAD.search(blob) or places.home().search(blob) or remote_ru:
        return True, ""
    return False, "russia-only"


class Detail:
    """Rate-limited detail fetches, at most DETAIL_LIMIT per source per run."""

    def __init__(self, ua=UA):
        self.left, self.last, self.ua = DETAIL_LIMIT, 0.0, ua

    def get(self, url):
        if self.left <= 0:
            return None
        self.left -= 1
        wait = PAUSE - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
        try:
            return fetch(url, self.ua)[1]
        except Exception:  # noqa: BLE001  one broken page must not stop the source
            return None


STATS = {}  # per-source counters of the last run, for logs and tests


def _count(source, key):
    STATS.setdefault(source, {}).setdefault(key, 0)
    STATS[source][key] += 1


# ---------------------------------------------------------------- getmatch

def _getmatch_place(offer):
    """(abroad_ok, relocation, regions, remote_in_russia) from getmatch location requirements."""
    abroad, reloc, regions, remote_ru = False, False, [], False
    for loc in offer.get("location_requirements") or []:
        if loc.get("exclude"):
            continue
        fmt = loc.get("format") or ""
        ancestors = loc.get("ancestors") or []
        label = loc.get("city") or loc.get("country") or loc.get("location_id")
        regions.append(f"{label} ({fmt})")
        if fmt.startswith("relocation"):
            place = " ".join([loc.get("city") or "", loc.get("country") or "", loc.get("location_id") or "",
                              *ancestors])
            if not reloc_ok(place):
                continue  # relocation to a place the user does not want
            reloc = True
            abroad = True
        elif fmt == "remote":
            lid = loc.get("location_id") or ""
            # Remote counts when open to the whole world, to Europe/EMEA or to the home country.
            if lid in ("_cu-world", "_cu-europe", "_cu-emea") or places.home().search(" ".join([lid, *ancestors])):
                abroad = True
            elif "russia" in ancestors or "russia" in lid:
                remote_ru = True
    return abroad, reloc, regions, remote_ru


def getmatch():
    specs = settings.section("sources").get("getmatch_specializations") or []
    if not specs:
        return []
    query = urllib.parse.urlencode([("sp", s) for s in specs])
    offers, offset = [], 0
    while offset < 200:
        page = get(f"https://getmatch.ru/api/offers?{query}&limit=50&offset={offset}")
        offers += page.get("offers") or []
        offset += 50
        if offset >= (page.get("meta") or {}).get("total", 0):
            break
    detail, out = Detail(), []
    # relocation and foreign-currency offers first: they are the ones that fit
    offers.sort(key=lambda o: (not _getmatch_place(o)[1], (o.get("salary_currency") or "RUB") == "RUB"))
    for o in offers:
        title, company = o.get("position") or "", (o.get("company") or {}).get("name") or ""
        salary = None
        if o.get("salary_currency") and not o.get("salary_hidden"):
            salary = {"min": o.get("salary_display_from"), "max": o.get("salary_display_to"),
                      "currency": o.get("salary_currency"), "period": "month",
                      "taxes": o.get("salary_taxes")}
        abroad, reloc, regions, remote_ru = _getmatch_place(o)
        if o.get("location_requirements") and not (abroad or reloc or remote_ru):
            _count("getmatch", "drop:location")  # getmatch states geography: nothing open to the candidate
            continue
        keep, reason = keep_ru(title, company, salary, abroad or reloc, remote_ru=remote_ru)
        if not keep:
            _count("getmatch", f"drop:{reason}")
            continue
        url = "https://getmatch.ru" + (o.get("url") or f"/vacancies/{o['id']}")
        desc = o.get("offer_description") or ""
        full = detail.get(f"https://getmatch.ru/api/offers/{o['id']}")
        if full:
            try:
                d = json.loads(full)
                desc = d.get("description_html") or d.get("offer_description") or desc
                if d.get("english_level"):
                    desc += f"\n\nEnglish: {d['english_level'].get('name')}"
            except ValueError:
                pass
        _count("getmatch", "kept")
        out.append({
            "id": vid("gm", str(o["id"])), "source": "getmatch", "title": title, "company": company,
            "url": ats_link(desc) or url, "regions": regions or ["not stated"], "salary": salary,
            "grades": None, "employee_type": "relocation" if reloc else None,
            "created_at": epoch(o.get("published_at")), "description": text(desc),
        })
    return out


# ---------------------------------------------------------------- Habr Career

def habr():
    cards = {}
    for q in settings.section("search").get("queries") or []:
        for page in (1, 2):
            url = "https://career.habr.com/api/frontend/vacancies?" + urllib.parse.urlencode(
                {"q": q, "type": "all", "sort": "date", "page": page, "per_page": 25})
            data = get(url)
            for v in data.get("list") or []:
                if not v.get("archived"):
                    cards.setdefault(v["id"], v)
            if page >= (data.get("meta") or {}).get("totalPages", 1):
                break
    detail, out = Detail(), []
    for v in cards.values():
        title = v.get("title") or ""
        company = (v.get("company") or {}).get("title") or ""
        s = v.get("salary") or {}
        salary = {"min": s.get("from"), "max": s.get("to"), "currency": s.get("currency"), "period": "month"} \
            if s.get("currency") else None
        regions = [l.get("title") for l in v.get("locations") or [] if l.get("title")]
        if not places.title_ok(title):
            _count("habr", "drop:title")
            continue
        if rub_too_low(salary):
            _count("habr", "drop:rub")
            continue
        if places.skip_companies().search(company):
            _count("habr", "drop:company")
            continue
        page = detail.get("https://career.habr.com" + v["href"])
        if page is None:
            _count("habr", "drop:no-detail")
            continue
        job = ld_job(page)
        desc = html.unescape(job.get("description") or "")
        base = (job.get("baseSalary") or {})
        if not salary and base.get("currency"):
            val = base.get("value") or {}
            salary = {"min": val.get("minValue"), "max": val.get("maxValue"), "currency": base["currency"],
                      "period": (val.get("unitText") or "month").lower()}
        keep, reason = keep_ru(title, company, salary, False, desc + " " + " ".join(regions),
                               remote_ru=bool(v.get("remoteWork")))
        if not keep:
            _count("habr", f"drop:{reason}")
            continue
        _count("habr", "kept")
        out.append({
            "id": vid("habr", str(v["id"])), "source": "habr", "title": title, "company": company,
            "url": ats_link(page) or "https://career.habr.com" + v["href"],
            "regions": regions or (["remote"] if v.get("remoteWork") else ["not stated"]), "salary": salary,
            "grades": (v.get("salaryQualification") or {}).get("title"),
            "employee_type": (v.get("employment") or None),
            "created_at": epoch((v.get("publishedDate") or {}).get("date") or job.get("datePosted")),
            "description": text(desc),
        })
    return out


# ---------------------------------------------------------------- GeekJob

_MONEY = re.compile(r"([\d.,]+)\s*([KkКк])?")


def _geekjob_salary(raw):
    """'5K — 5.5K $' -> {'min': 5000, 'max': 5500, 'currency': 'USD'}; None when empty."""
    raw = (raw or "").strip()
    if not raw:
        return None
    cur = "RUB" if "₽" in raw or "руб" in raw.lower() else "USD" if "$" in raw else "EUR" if "€" in raw else None
    nums = []
    for n, k in _MONEY.findall(raw):
        try:
            nums.append(int(float(n.replace(",", ".")) * (1000 if k else 1)))
        except ValueError:
            pass
    return {"min": nums[0] if nums else None, "max": nums[1] if len(nums) > 1 else None, "currency": cur,
            "period": "month", "raw": raw}


def geekjob():
    cards = {}
    for q in settings.section("search").get("queries") or []:
        data = get("https://geekjob.ru/json/find/vacancy?" + urllib.parse.urlencode({"qs": q, "page": 1}))
        for v in data.get("data") or []:
            cards.setdefault(v["id"], v)
    detail, out = Detail(), []
    for v in cards.values():
        title = v.get("position") or ""
        company = (v.get("company") or {}).get("name") or ""
        salary = _geekjob_salary(v.get("salary"))
        fmt = v.get("jobFormat") or {}
        country = v.get("country") or ""
        reloc_allowed = bool(fmt.get("relocate")) and country not in ("Россия", "Беларусь") and \
            reloc_ok(f"{country} {v.get('city') or ''}")
        abroad = reloc_allowed or (bool(fmt.get("remote")) and country not in ("Россия", "Беларусь"))
        if fmt.get("relocate") and not fmt.get("remote") and not reloc_allowed and country:
            _count("geekjob", "drop:relocation-destination")
            continue
        if not places.title_ok(title):
            _count("geekjob", "drop:title")
            continue
        if rub_too_low(salary):
            _count("geekjob", "drop:rub")
            continue
        page = detail.get(f"https://geekjob.ru/vacancy/{v['id']}")
        job = ld_job(page or "")
        desc = html.unescape(job.get("description") or "")
        keep, reason = keep_ru(title, company, salary, abroad, desc, remote_ru=bool(fmt.get("remote")))
        if not keep:
            _count("geekjob", f"drop:{reason}")
            continue
        _count("geekjob", "kept")
        regions = [x for x in (country, v.get("city")) if x] or ["not stated"]
        if fmt.get("remote"):
            regions.append("remote")
        if fmt.get("relocate"):
            regions.append("relocation")
        out.append({
            "id": vid("gj", v["id"]), "source": "geekjob", "title": title, "company": company,
            "url": ats_link(page) or f"https://geekjob.ru/vacancy/{v['id']}", "regions": regions,
            "salary": salary, "grades": None, "employee_type": None,
            "created_at": epoch(job.get("datePosted")), "description": text(desc),
        })
    return out


SOURCES = {"habr": habr, "getmatch": getmatch, "geekjob": geekjob}


if __name__ == "__main__":
    import sys
    names = sys.argv[1:] or list(SOURCES)
    for name in names:
        t = time.time()
        try:
            jobs = SOURCES[name]()
            print(f"== {name}: {len(jobs)} kept in {time.time() - t:.0f}s, stats {STATS.get(name)}")
            for j in jobs[:8]:
                print("  ", j["title"][:60], "|", j["company"], "|", j["salary"] and j["salary"].get("currency"),
                      "|", j["regions"][:2], "|", j["url"][:80], "| desc", len(j["description"]))
        except Exception as exc:  # noqa: BLE001
            print(f"== {name}: ERROR {type(exc).__name__}: {exc}  stats {STATS.get(name)}")
