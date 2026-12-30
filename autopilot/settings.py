"""Everything personal lives outside the code: config/ (facts, prompts, search) and .env (secrets).

config/ is created from config.example/ on the first start and is never committed. Files are read on every
run, so an edit made in the dashboard ("Настройки") or in an editor works from the next run, no restart.
"""
import datetime
import json
import os
import re
import shutil
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG = os.environ.get("CONFIG_DIR") or os.path.join(ROOT, "config")
EXAMPLE = os.environ.get("CONFIG_EXAMPLE_DIR") or os.path.join(ROOT, "config.example")
STATE = os.environ.get("STATE_DIR") or os.path.join(ROOT, "data", "autopilot")
DRY = os.environ.get("DRY_RUN") == "1"  # print instead of sending anything, keep a separate ledger


def bootstrap():
    """Copies the example files that config/ does not have yet. Never overwrites."""
    for folder, _, names in os.walk(EXAMPLE):
        for name in names:
            src = os.path.join(folder, name)
            dst = os.path.join(CONFIG, os.path.relpath(src, EXAMPLE))
            if not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(src, dst)


def read(name):
    """A config file; the example is used while the user has no copy of their own."""
    path = os.path.join(CONFIG, name)
    if not os.path.exists(path):
        path = os.path.join(EXAMPLE, name)
    with open(path, encoding="utf-8") as f:
        return f.read()


def profile():
    return tomllib.loads(read("profile.toml"))


def section(name):
    return profile().get(name) or {}


def person():
    return section("person")


def cv():
    return json.loads(read("cv.json"))


def secret(name):
    return (os.environ.get(name) or "").strip()


def mode():
    """review: prepare everything, send nothing (default). auto: also send."""
    return "auto" if os.environ.get("AUTOPILOT_MODE", "review").strip().lower() == "auto" else "review"


def problems():
    """What still has to be filled in before the first real run; an empty list means ready."""
    out = []
    p = person()
    if not p.get("full_name") or p.get("email", "").endswith("example.com") or "@" not in p.get("email", ""):
        out.append("config/profile.toml: впиши своё имя и почту в [person]")
    if read("candidate.md") == _example("candidate.md"):
        out.append("config/candidate.md: опиши свой опыт (сейчас там вымышленный кандидат)")
    if read("cv.json") == _example("cv.json"):
        out.append("config/cv.json: впиши своё резюме (сейчас там вымышленный кандидат)")
    return out


def _example(name):
    try:
        with open(os.path.join(EXAMPLE, name), encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def variables():
    """Values for {{placeholders}} in the prompts."""
    p = person()
    return {"name": p.get("full_name", ""), "name_ru": p.get("full_name_ru") or p.get("full_name", ""),
            "first_name": p.get("first_name", ""), "first_name_ru": p.get("first_name_ru") or p.get("first_name", ""),
            "city": p.get("city", ""), "country": p.get("country", ""), "signature": p.get("signature", "")}


def prompt(name, **extra):
    """config/prompts/<name>.md with {{placeholders}} filled in; an unknown placeholder is left as it is."""
    values = {**variables(), **extra}
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(values.get(m.group(1), m.group(0))), read(f"prompts/{name}.md"))


def words(patterns):
    """One case-insensitive regex from a list of regex fragments; an empty list matches nothing."""
    return re.compile("|".join(f"(?:{p})" for p in patterns or []) or r"(?!)", re.I)


def now():
    """Local time with its offset, so that the dashboard shows it right in any time zone."""
    return datetime.datetime.now().astimezone().isoformat(timespec="minutes")


def state(name):
    os.makedirs(STATE, exist_ok=True)
    return os.path.join(STATE, name)


def load_state(name, default):
    try:
        with open(state(name), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_state(name, value):
    path = state(name)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)
