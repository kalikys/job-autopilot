"""Unit tests for the parts of ats.py that need no browser: url detection, option matching, classification.

Run: python3 -m pytest tests/test_ats.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import ats  # noqa: E402


def q(label, qtype="text", options=None, required=False):
    return {"id": "q0", "label": label, "type": qtype, "options": options or [], "required": required}


def test_detect():
    assert ats.detect("https://job-boards.greenhouse.io/gitlab/jobs/8860302002") == "greenhouse"
    assert ats.detect("https://boards.greenhouse.io/embed/job_app?for=datadog&token=8257324") == "greenhouse"
    assert ats.detect("https://job-boards.eu.greenhouse.io/acme/jobs/1") == "greenhouse"
    assert ats.detect("https://boards.greenhouse.io/embed/job_app?token=8257324") == "greenhouse"
    assert ats.detect("https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd") == "lever"
    assert ats.detect("https://jobs.eu.lever.co/acme/6ed76ce8/apply") == "lever"
    assert ats.detect("https://jobs.ashbyhq.com/notion/1fc309c8-da20-4ff2-84c7-8b863ece2b0a") == "ashby"
    assert ats.detect("https://jobs.lever.co/palantir") is None
    assert ats.detect("https://acme.wd5.myworkdayjobs.com/en-US/careers/job/1") is None
    assert ats.detect("https://example.com/careers?gh_jid=abc") is None
    assert ats.detect("https://job-boards.greenhouse.io/gitlab") is None


def test_detect_rejects_lookalikes():
    for url in ("https://evil-greenhouse.io/gitlab/jobs/1",
                "https://boards.greenhouse.io.evil.com/gitlab/jobs/1",
                "https://job-boards.greenhouse.io.evil.com/gitlab/jobs/1",
                "https://jobs.lever.co.attacker.net/acme/123",
                "https://notjobs.lever.co/acme/123",
                "https://jobs.ashbyhq.com.evil.net/acme/123",
                "http://job-boards.greenhouse.io/gitlab/jobs/8860302002",
                "http://jobs.lever.co/acme/123",
                "javascript:alert(1)//jobs.lever.co/acme/123",
                # company careers page with an embedded Greenhouse id: board token unknown
                "https://careers.datadoghq.com/detail/8257324/?gh_jid=8257324"):
        assert ats.detect(url) is None, url
    assert ats.detect("https://JOBS.LEVER.CO./acme/123") == "lever"


def test_allowed_host_after_redirect():
    assert ats.on_allowed_host("https://job-boards.greenhouse.io/datadog/jobs/1", "greenhouse")
    assert not ats.on_allowed_host("https://careers.datadoghq.com/x", "greenhouse")
    assert not ats.on_allowed_host("https://jobs.lever.co.evil.net/x", "lever")
    assert ats.detect("") is None
    assert ats.detect(None) is None


def test_form_url():
    assert ats.form_url("https://jobs.lever.co/palantir/abc-123") == "https://jobs.lever.co/palantir/abc-123/apply"
    assert ats.form_url("https://jobs.lever.co/palantir/abc-123/apply") == "https://jobs.lever.co/palantir/abc-123/apply"
    assert ats.form_url("https://jobs.ashbyhq.com/notion/xyz") == "https://jobs.ashbyhq.com/notion/xyz/application"
    url = "https://job-boards.greenhouse.io/gitlab/jobs/8860302002"
    assert ats.form_url(url) == url


def test_best_option():
    yes_no = ["Yes", "No"]
    assert ats.best_option("No", yes_no) == 1
    assert ats.best_option("yes", yes_no) == 0
    assert ats.best_option("Yes, I am authorized", ["No", "Yes, I am authorized to work"]) == 1
    assert ats.best_option("Georgia", ["Germany", "Georgia", "Ghana"]) == 1
    assert ats.best_option("Decline To Self Identify", ["Male", "Female", "Decline To Self Identify"]) == 2
    assert ats.best_option("something else entirely", yes_no) is None
    assert ats.best_option("", yes_no) is None


def test_classify_standard():
    assert ats.classify(q("First Name")) == "standard:first_name"
    assert ats.classify(q("Preferred First Name")) == "standard:first_name"
    assert ats.classify(q("Full name")) == "standard:full_name"
    assert ats.classify(q("Name")) == "standard:full_name"
    assert ats.classify(q("Email")) == "standard:email"
    assert ats.classify(q("LinkedIn Profile")) == "standard:linkedin"
    assert ats.classify(q("Resume/CV", "file", required=True)) == "standard:resume"
    assert ats.classify(q("Cover Letter", "file")) == "standard:cover_letter"
    assert ats.classify(q("ADDITIONAL INFORMATION", "textarea")) == "standard:cover_letter"
    assert ats.classify(q("Current location")) == "standard:location"


def test_classify_not_standard():
    assert ats.classify(q("Name Pronunciation | How do you pronounce your name?")) == "ask"
    assert ats.classify(q("Referred by (name)")) == "ask"
    # a yes/no about the current employer is a question, not the "current company" text field
    assert ats.classify(q("Are you subject to restrictions with your current employer?", "combobox",
                          ["Yes", "No"], True)) == "ask"
    assert ats.classify(q("Why do you want to work here?", "textarea")) == "ask"
    assert ats.classify(q("Portfolio sample", "file", required=False)) == "skip"
    assert ats.classify(q("Work sample", "file", required=True)) == "ask"


def test_classify_eeo_and_consent():
    assert ats.classify(q("Gender", "combobox")) == "eeo"
    assert ats.classify(q("Veteran Status", "radio", ["I am not", "Decline"])) == "eeo"
    assert ats.classify(q("What is your current age?", "radio", ["18-24", "Prefer not"])) == "eeo"
    assert ats.classify(q("Language", "select", ["English"])) != "eeo"
    assert ats.classify(q("I agree to the privacy policy", "checkbox", ["I agree"], True)) == "consent"
    assert ats.classify(q("Which tools do you use?", "checkbox", ["A", "B"], True)) == "ask"
    assert ats.classify(q("Keep me posted about future roles", "checkbox", ["Yes"], False)) == "ask"


def test_decline_pattern():
    for text in ("Decline To Self Identify", "I don't wish to answer", "Prefer not to say",
                 "I decline to self-identify for protected veteran status", "Choose not to disclose"):
        assert ats.DECLINE.search(text), text
    assert not ats.DECLINE.search("Male")


def test_public_question_cuts_long_lists():
    options = [f"University {i}" for i in range(500)] + ["Other - School Not Listed"]
    out = ats.public_question({"id": "q7", "label": "University", "type": "combobox", "options": options,
                               "required": True})
    assert out["type"] == "select"
    assert out["options_total"] == 501
    assert len(out["options"]) == ats.MAX_OPTIONS + 1
    assert out["options"][-1] == "Other - School Not Listed"
    short = ats.public_question({"id": "q1", "label": "x", "type": "radio", "options": ["Yes", "No"],
                                 "required": False})
    assert "options_total" not in short and short["options"] == ["Yes", "No"]
