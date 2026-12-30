"""Unit tests for src_ats_boards: title and location filters, URL building, parsing with inline fixtures."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import src_ats_boards as s  # noqa: E402


def test_titles():
    assert s.title_ok("Senior Site Reliability Engineer")
    assert s.title_ok("DevOps Engineer")
    assert s.title_ok("Platform Engineer, Managed Postgres")
    assert s.title_ok("Infrastructure Engineer")
    assert not s.title_ok("QA Automation Engineer (IJ Platform)")
    assert not s.title_ok("Engineering Manager, Platform")
    assert not s.title_ok("Product Lead - Infrastructure")
    assert not s.title_ok("Junior DevOps Engineer")


def test_locations():
    assert s.location_ok(["Remote - Europe"], "")
    assert s.location_ok(["Remote, Global"], "")
    assert s.location_ok(["Belgrade, Serbia"], "")
    assert s.location_ok(["Berlin, Germany"], "We offer relocation support to Berlin.")
    assert not s.location_ok(["Berlin, Germany"], "Office role, no support.")
    assert not s.location_ok(["Lisbon, Portugal"], "Relocation package included.")
    assert not s.location_ok(["Dubai, UAE"], "Relocation package included.")
    assert not s.location_ok(["Tel Aviv, Israel"], "Relocation package included.")
    assert s.location_ok(["New York, NY, United States"], "We provide visa sponsorship (H-1B).")
    assert not s.location_ok(["New York, NY, United States"], "Must be authorized to work in the US.")
    assert not s.location_ok(["Remote - United States"], "")
    assert not s.location_ok(["Remote"], "US only.")
    assert s.location_ok(["Remote"], "We hire anywhere in the world.")


def test_greenhouse_parse(monkeypatch):
    payload = {"jobs": [
        {"id": 123, "title": "DevOps Engineer", "absolute_url": "https://careers.example.com/?gh_jid=123",
         "location": {"name": "Remote - EMEA"}, "updated_at": "2026-10-15T10:00:00-04:00",
         "content": "&lt;p&gt;Kubernetes and Terraform&lt;/p&gt;"},
        {"id": 124, "title": "Account Executive", "absolute_url": "", "location": {"name": "Remote - EMEA"}},
    ]}

    def fake_get(url, as_json=True):
        return {"name": "Example"} if url.endswith("/boards/example") else payload
    monkeypatch.setattr(s, "get", fake_get)
    jobs = s._greenhouse_board("example")
    assert len(jobs) == 1
    j = jobs[0]
    assert j["url"] == "https://job-boards.greenhouse.io/example/jobs/123"
    assert j["company"] == "Example" and "Kubernetes" in j["description"] and j["created_at"] > 0


def test_lever_and_ashby_parse(monkeypatch):
    lever = [{"id": "a1", "text": "Site Reliability Engineer", "hostedUrl": "https://jobs.lever.co/acme/a1",
              "categories": {"location": "Remote - Europe", "commitment": "Full-time"}, "workplaceType": "remote",
              "createdAt": 1760000000000, "descriptionPlain": "Run our clusters."}]
    ashby = {"jobs": [{"id": "b1", "title": "Platform Engineer", "jobUrl": "https://jobs.ashbyhq.com/acme/b1",
                       "location": "Remote", "isRemote": True, "publishedAt": "2026-10-10T00:00:00Z",
                       "descriptionPlain": "Fully remote, hiring anywhere in Europe.", "employmentType": "FullTime"}]}
    monkeypatch.setattr(s, "get", lambda url, as_json=True: lever if "lever" in url else ashby)
    lj = s._lever_board("acme")
    aj = s._ashby_board("acme")
    assert lj[0]["url"] == "https://jobs.lever.co/acme/a1" and lj[0]["created_at"] == 1760000000
    assert aj[0]["url"] == "https://jobs.ashbyhq.com/acme/b1" and aj[0]["source"] == "ashby"
