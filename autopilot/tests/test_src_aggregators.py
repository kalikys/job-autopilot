"""Parsing tests for src_aggregators with small inline fixtures (no network)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import src_aggregators as s  # noqa: E402

SHAPE = {"id", "source", "title", "company", "url", "regions", "salary", "employee_type", "created_at", "description"}


def fake_get(responses):
    def get(url, as_json=True):
        for key, value in responses.items():
            if key in url:
                return value
        raise AssertionError(f"unexpected url {url}")
    return get


def test_iso_handles_offsets():
    assert s._iso("2026-10-19T11:47:56+00:00") == s._iso("2026-10-19T11:47:56Z")
    assert s._iso("2026-10-19T07:47:56-04:00") == s._iso("2026-10-19T11:47:56Z")
    assert s._iso("") == 0 and s._iso("garbage") == 0


def test_remoteok_skips_notice_and_keeps_attribution(monkeypatch):
    monkeypatch.setattr(s, "get", fake_get({"remoteok.com/api": [
        {"legal": "notice"},
        {"id": "1", "position": "DevOps Engineer", "company": "Acme", "epoch": "1792224050",
         "url": "https://remoteOK.com/remote-jobs/1", "apply_url": "https://jobs.lever.co/acme/abc",
         "location": "Worldwide", "salary_min": "60000", "salary_max": "90000", "description": "<p>Run k8s</p>"},
    ]}))
    jobs = s.remoteok()
    assert len(jobs) == 1 and set(jobs[0]) == SHAPE
    assert jobs[0]["url"] == "https://jobs.lever.co/acme/abc"
    assert "via RemoteOK https://remoteOK.com/remote-jobs/1" in jobs[0]["description"]
    assert jobs[0]["salary"]["min"] == 60000


def test_jobicy_dedups_across_tags(monkeypatch):
    job = {"id": 7, "url": "https://jobicy.com/jobs/7", "jobTitle": "SRE", "companyName": "X", "jobGeo": "Anywhere",
           "pubDate": "2026-10-19T11:47:56+00:00", "jobDescription": "<p>text</p>", "jobType": ["Full-Time"]}
    monkeypatch.setattr(s, "get", fake_get({"jobicy.com": {"jobs": [job]}}))
    jobs = s.jobicy()
    assert len(jobs) == 1 and jobs[0]["regions"] == ["Anywhere"] and jobs[0]["employee_type"] == "Full-Time"


def test_arbeitnow_keeps_remote_or_visa_only(monkeypatch):
    data = {"data": [
        {"slug": "a", "title": "DevOps", "company_name": "A", "remote": True, "url": "u1", "location": "Berlin",
         "tags": [], "description": "x", "created_at": 1},
        {"slug": "b", "title": "DevOps", "company_name": "B", "remote": False, "url": "u2", "location": "Berlin",
         "tags": [], "description": "We offer relocation support", "created_at": 1},
        {"slug": "c", "title": "DevOps", "company_name": "C", "remote": False, "url": "u3", "location": "Berlin",
         "tags": [], "description": "Onsite only", "created_at": 1},
    ], "links": {"next": None}}
    monkeypatch.setattr(s, "get", fake_get({"arbeitnow.com": data}))
    assert [j["company"] for j in s.arbeitnow()] == ["A", "B"]


def test_workingnomads_filters_categories(monkeypatch):
    monkeypatch.setattr(s, "get", fake_get({"workingnomads.com": [
        {"url": "u1", "title": "DevOps", "category_name": "Development", "pub_date": "2026-10-15T14:12:21-04:00"},
        {"url": "u2", "title": "Video Creator", "category_name": "Marketing", "pub_date": "2026-10-15T14:12:21-04:00"},
    ]}))
    assert [j["url"] for j in s.workingnomads()] == ["u1"]


EUR_HTML = """<li id="job_listing-1" class="job_listing job-type-full-time" data-title="Site Reliability Engineer at Tyk" data-href="https://euremotejobs.com/job/sre-5/">
<a href="https://euremotejobs.com/job/sre-5/" class="job_listing-clickbox"></a>
<div class="job_listing-about"><div class="job_listing-position"><h3 class="job_listing-title">Site Reliability Engineer</h3>
<div class="job_listing-company"><strong>Tyk Technologies</strong></div></div>
<div class="job_listing-location"><a class="google_map_link" href="http://maps">EMEA</a></div>
<ul class="job_listing-meta"><li class="job_listing-type job-type full-time">Full Time</li>
<li class="job_listing-date">Posted 2 days ago</li></ul></div></li>
<li id="job_listing-2" class="job_listing" data-title="DevOps at B" data-href="https://euremotejobs.com/job/devops-b/">
<h3 class="job_listing-title">DevOps Engineer</h3><strong>B</strong>
<li class="job_listing-date">Posted 3 weeks ago</li></li>"""


def test_parse_euremotejobs():
    now = 1_800_000_000
    jobs = s.parse_euremotejobs(EUR_HTML, now=now)
    assert [j["title"] for j in jobs] == ["Site Reliability Engineer", "DevOps Engineer"]
    assert jobs[0]["company"] == "Tyk Technologies" and jobs[0]["regions"] == ["EMEA"]
    assert jobs[0]["employee_type"] == "Full Time" and jobs[0]["created_at"] == now - 2 * 86400
    assert jobs[1]["created_at"] == now - 21 * 86400 and jobs[1]["url"] == "https://euremotejobs.com/job/devops-b/"


EUR_PAGE = """<div class="job_listing-description job-overview col-md-10"><h2>Overview</h2>
<p>ABOUT ANDROMEDA</p><p>Requirements: GPU clusters, InfiniBand, NCCL.</p>
<p>Tagged as: AI, DevOps</p></div><div class="job_application application">
<a href="https://jobs.ashbyhq.com/andromeda/c01/application?utm_source=jobs&#038;utm_medium=euremotejobs" target="_blank"
 class="application_button_link button" rel="nofollow">Apply</a></div>"""


def test_parse_euremotejobs_page():
    desc, apply = s.parse_euremotejobs_page(EUR_PAGE)
    assert "InfiniBand" in desc and "Tagged as" not in desc and "<p>" not in desc
    assert apply == "https://jobs.ashbyhq.com/andromeda/c01/application?utm_source=jobs&utm_medium=euremotejobs"
    assert s.parse_euremotejobs_page("<html>no job here</html>") == ("", None)


def test_euremotejobs_fetches_pages_only_for_new(monkeypatch):
    import boards_collect
    seen_id = s.vid("eur", "https://euremotejobs.com/job/devops-b/")
    monkeypatch.setattr(boards_collect, "load_seen", lambda: {seen_id: 1})
    monkeypatch.setattr(s.time, "sleep", lambda _: None)
    calls = []

    def get(url, as_json=True):
        calls.append(url)
        if "get_listings" in url:
            return {"html": EUR_HTML}
        if url == "https://euremotejobs.com/job/sre-5/":
            return EUR_PAGE
        raise AssertionError(f"unexpected url {url}")
    monkeypatch.setattr(s, "get", get)
    jobs = {j["title"]: j for j in s.euremotejobs()}
    assert "InfiniBand" in jobs["Site Reliability Engineer"]["description"]
    assert jobs["Site Reliability Engineer"]["url"].startswith("https://jobs.ashbyhq.com/andromeda/")
    assert jobs["DevOps Engineer"]["description"].startswith("NO JOB TEXT")  # already seen: no page fetch
    assert "https://euremotejobs.com/job/devops-b/" not in calls


def test_euremotejobs_page_failure_keeps_stub(monkeypatch):
    job = s.parse_euremotejobs(EUR_HTML, now=1)[0]

    def boom(url, as_json=True):
        raise OSError("timeout")
    monkeypatch.setattr(s, "get", boom)
    assert s.add_euremotejobs_page(job) is False
    assert job["description"].startswith("NO JOB TEXT") and job["url"] == "https://euremotejobs.com/job/sre-5/"


def test_fourdayweek_uses_detail_apply_url(monkeypatch):
    monkeypatch.setattr(s, "get", fake_get({
        "api/jobs?category=devops": {"jobs": [
            {"slug": "x", "title": "DevOps", "work_arrangement": "remote", "posted": 5},
            {"slug": "y", "title": "Ops", "work_arrangement": "onsite", "posted": 5},
        ]},
        "api/jobs/x": {"job": {"title": "DevOps Engineer", "company_name": "C", "apply_url": "https://jobs.ashbyhq.com/c/1",
                               "locations": [{"country": "Germany", "continent": "Europe"}], "posted": 9,
                               "salary_lower": 6000000, "salary_upper": 7000000, "salary_currency": "EUR",
                               "salary_period": "year", "description_html": "Run things"}},
    }))
    jobs = s.fourdayweek()
    assert len(jobs) == 1
    assert jobs[0]["url"] == "https://jobs.ashbyhq.com/c/1" and jobs[0]["regions"] == ["Germany, Europe"]
    assert jobs[0]["salary"] == {"min": 60000, "max": 70000, "currency": "EUR", "period": "year"}


def test_parse_hn_comment():
    comment = {"id": 42, "author": "acme", "created_at_i": 1790866957,
               "text": "Acme | Senior DevOps Engineer | REMOTE (EU) | Full-time<p>We run Kubernetes."
                       ' Apply: <a href="https:&#x2F;&#x2F;jobs.lever.co&#x2F;acme&#x2F;1">link</a>'}
    job = s.parse_hn_comment(comment)
    assert job["company"] == "Acme"
    assert job["title"] == "Acme | Senior DevOps Engineer | REMOTE (EU) | Full-time"
    assert job["url"] == "https://jobs.lever.co/acme/1"
    assert "REMOTE (EU)" in job["regions"]
    assert job["description"].endswith("https://news.ycombinator.com/item?id=42")


def test_parse_hn_comment_filters_and_falls_back():
    assert s.parse_hn_comment({"id": 1, "author": "x", "text": "Shop | Frontend | Onsite NYC<p>React"}) is None
    job = s.parse_hn_comment({"id": 2, "author": "x", "text": "Co | Platform Engineer | Remote (Europe)<p>no links here"})
    assert job["url"] == "https://news.ycombinator.com/item?id=2"


def test_sources_contract():
    assert set(s.SOURCES) == {"remoteok", "jobicy", "arbeitnow", "workingnomads", "euremotejobs", "fourdayweek", "hn"}


def job(source, title, regions, description=""):
    return {"source": source, "title": title, "regions": regions, "description": description}


def test_location_rule():
    ok = s.location_ok
    assert ok(job("hn", "Acme | DevOps | REMOTE (EU)", ["REMOTE (EU)"]))
    assert ok(job("jobicy", "SRE", ["Anywhere"]))
    assert not ok(job("jobicy", "SRE", ["LATAM"]))  # remote but only from an excluded region
    assert ok(job("euremotejobs", "SRE", ["Europe", "LATAM"]))  # remote, Europe included
    assert not ok(job("arbeitnow", "DevOps", ["Lisbon"]))  # on-site Portugal
    assert not ok(job("hn", "Co | SRE | Onsite Tel Aviv", ["Onsite Tel Aviv"]))
    assert not ok(job("hn", "Co | SRE | Dubai, UAE", ["Dubai, UAE"]))
    assert ok(job("arbeitnow", "DevOps", ["Berlin"]))  # on-site Europe
    assert not ok(job("hn", "Co | SRE | Onsite New York", ["Onsite New York"]))  # US without visa
    assert ok(job("hn", "Co | SRE | Onsite New York", ["Onsite New York"], "We sponsor visas"))
    assert ok(job("fourdayweek", "DevOps", ["Serbia, Europe"]))  # home
