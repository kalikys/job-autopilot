"""The "Настройки" page: the prompts, the facts, the CV and the search settings, edited in the browser.

The files live in config/ and are plain text, so an editor works as well. Every save keeps the previous
version in data/dashboard/config-history. A file that would break the autopilot is refused with the reason.
"""
import json
import os
import re
import shutil
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[2]
KEEP = 30  # versions per file
MODES = ("SCORE", "PREPARE", "TGINTRO", "TRANSLATE", "ANSWER", "SALARY")

# name, title, group, text that must stay in the file because the code relies on it
FILES = [
    ("candidate.md", "Опыт и факты", "О тебе", ()),
    ("cv.json", "Резюме", "О тебе", ()),
    ("profile.toml", "Анкета и поиск", "О тебе", ()),
    ("companies.json", "Сайты компаний", "О тебе", ()),
    ("criteria.md", "Критерии и зарплата", "Промпты", ()),
    ("prompts/letter_style.md", "Стиль писем", "Промпты", ()),
    ("prompts/prepare.md", "Системный промпт", "Промпты", MODES),
    ("prompts/letter.md", "Письмо по кнопке", "Промпты", ("{{lang}}", "{{style}}")),
    ("prompts/inbox.md", "Разбор ответов", "Промпты", ('"key"', '"related"', '"kind"')),
    ("prompts/chat.md", "Чат в Telegram", "Промпты", ()),
]
BY_NAME = {f[0]: f for f in FILES}

router = APIRouter(prefix="/api/settings")


def config_dir() -> Path:
    return Path(os.environ.get("CONFIG_DIR") or ROOT / "config")


def example_dir() -> Path:
    return Path(os.environ.get("CONFIG_EXAMPLE_DIR") or ROOT / "config.example")


def bootstrap() -> None:
    """Copies the example files that config/ does not have yet. Never overwrites."""
    for name in BY_NAME:
        target = config_dir() / name
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(example_dir() / name, target)


def read(name: str) -> str:
    path = config_dir() / name
    return (path if path.exists() else example_dir() / name).read_text(encoding="utf-8")


def name_slug() -> str:
    """'Alex Ivanov' -> 'Alex-Ivanov', for the names of downloaded files."""
    try:
        full = tomllib.loads(read("profile.toml")).get("person", {}).get("full_name", "")
    except (OSError, tomllib.TOMLDecodeError):
        full = ""
    return re.sub(r"[^A-Za-z0-9]+", "-", full).strip("-") or "Candidate"


def check(name: str, text: str) -> None:
    """Raises 400 with a readable reason when the autopilot could not work with this text."""
    if not text.strip():
        raise HTTPException(400, "Файл пустой")
    missing = [m for m in BY_NAME[name][3] if m not in text]
    if missing:
        raise HTTPException(400, "Верни в текст: " + ", ".join(missing) + ". На это опирается код")
    if name.endswith(".toml"):
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise HTTPException(400, f"Ошибка в TOML: {exc}")
        patterns = [p for section, keys in (("search", ("titles", "skip_titles", "skip_companies")),
                                            ("places", ("home", "wanted", "unwanted", "remote_regions")),
                                            ("limits", ("hands_off",)))
                    for key in keys for p in (data.get(section) or {}).get(key) or []]
        patterns += list(((data.get("places") or {}).get("priority") or {}).values())
        for pattern in patterns:
            try:
                re.compile(pattern)
            except (re.error, TypeError) as exc:
                raise HTTPException(400, f"Неверный шаблон {pattern!r}: {exc}")
        if not isinstance(data.get("person"), dict):
            raise HTTPException(400, "Нет раздела [person]")
    if name.endswith(".json"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise HTTPException(400, f"Ошибка в JSON, строка {exc.lineno}: {exc.msg}")
        if name == "cv.json":
            check_cv(data)
        elif not isinstance(data, dict) or not all(isinstance(v, list) for k, v in data.items() if not k.startswith("_")):
            raise HTTPException(400, 'Нужен вид {"greenhouse": ["компания"], "lever": [], "ashby": []}')


def check_cv(data) -> None:
    if not isinstance(data, dict) or not all(isinstance(data.get(k), dict) and data[k] for k in ("roles", "locations", "variants")):
        raise HTTPException(400, "В резюме нужны разделы roles, locations и variants")
    for key, variant in data["variants"].items():
        need = {"role": str, "location": str, "headings": dict, "summary": list, "jobs": list, "skills": dict}
        for field, kind in need.items():
            if not isinstance(variant, dict) or not isinstance(variant.get(field), kind):
                raise HTTPException(400, f"Вариант {key}: нет поля {field} или оно не того типа")
        for field in ("summary", "experience", "stack", "education", "skills", "projects", "languages"):
            if field not in variant["headings"]:
                raise HTTPException(400, f"Вариант {key}: нет заголовка headings.{field}")
        for n, job in enumerate(variant["jobs"], 1):
            if not isinstance(job, dict) or not all(job.get(f) for f in ("role", "company", "period", "points")):
                raise HTTPException(400, f"Вариант {key}, работа {n}: нужны role, company, period и points")


def known(name: str) -> str:
    if name not in BY_NAME:
        raise HTTPException(404, "not found")
    return name


def versions_dir(request: Request, name: str) -> Path:
    return request.app.state.history_dir / name.replace("/", "__")


def write(request: Request, name: str, text: str) -> None:
    current = read(name)
    if text == current:
        return
    history = versions_dir(request, name)
    history.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S-%fZ")
    (history / stamp).write_text(current, encoding="utf-8")
    for old in sorted(history.iterdir())[:-KEEP]:
        old.unlink()
    path = config_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def file_json(request: Request, name: str) -> dict:
    history = versions_dir(request, name)
    versions = sorted((p.name for p in history.iterdir()), reverse=True) if history.is_dir() else []
    text = read(name)
    return {"name": name, "title": BY_NAME[name][1], "text": text,
            "is_default": text == (example_dir() / name).read_text(encoding="utf-8"),
            "versions": [{"id": v, "at": re.sub(r"T(\d\d)-(\d\d)-(\d\d)-\d+Z", r"T\1:\2:\3Z", v)} for v in versions]}


class TextIn(BaseModel):
    text: str = Field(max_length=300_000)


@router.get("/files")
def list_files():
    return [{"name": n, "title": t, "group": g, "is_default": read(n) == (example_dir() / n).read_text(encoding="utf-8")}
            for n, t, g, _ in FILES]


@router.get("/version")
def get_version(name: str, id: str, request: Request):
    path = versions_dir(request, known(name)) / id
    if not re.fullmatch(r"[\dTZ-]+", id) or not path.is_file():
        raise HTTPException(404, "not found")
    return {"text": path.read_text(encoding="utf-8")}


@router.get("/default")
def get_default(name: str):
    return {"text": (example_dir() / known(name)).read_text(encoding="utf-8")}


@router.get("/files/{name:path}")
def get_file(name: str, request: Request):
    return file_json(request, known(name))


@router.put("/files/{name:path}")
def put_file(name: str, body: TextIn, request: Request):
    text = body.text.replace("\r\n", "\n")
    check(known(name), text)
    write(request, name, text)
    return file_json(request, name)
