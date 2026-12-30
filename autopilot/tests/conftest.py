import os
import sys
import tempfile
import tomllib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
# Modules compute their state paths on import, so the test folder is chosen before that.
BASE = tempfile.mkdtemp(prefix="job-autopilot-tests-")
os.environ.update(STATE_DIR=BASE + "/state", CONFIG_DIR=BASE + "/config", AUTOPILOT_MODE="review")
for name in ("HIRIFY_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GMAIL_USER", "GMAIL_APP_PASSWORD",
             "DRY_RUN", "AI_PROVIDER", "AI_MODEL"):
    os.environ.pop(name, None)

import settings  # noqa: E402

RULES = {
    "search": {"queries": ["devops"], "titles": ["devops", r"\bsre\b", "site reliability", "platform engineer", "infrastructure"],
               "skip_titles": ["junior", "стаж[её]р", r"\blead\b", "manager", "product owner", "руководител"],
               "skip_companies": ["globex"], "min_rub": 200000},
    "places": {"country_code": "RS", "home": ["serbia", "сербия", "belgrade", "белград"],
               "remote_regions": ["europe", "европ", r"\bemea\b", r"\beu\b"],
               "wanted": ["germany", "германи", "berlin", "берлин", "cyprus", "кипр"],
               "unwanted": ["portugal", "португал", "lisbon", "turkey", "uae", "оаэ", "dubai", "дубай", "israel", "tel aviv", "latam"],
               "priority": {"Германия": "germany|berlin"}},
}


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    """The tests have their own search rules: editing the example config must not break them."""
    base = tomllib.loads(settings.read("profile.toml"))
    monkeypatch.setattr(settings, "profile", lambda: {**base, **RULES})
