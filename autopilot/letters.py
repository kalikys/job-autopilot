"""Writes the cover letters requested on an application page of the dashboard ("Написать письмо").

Takes requests from the dashboard queue, writes each letter with the model and posts it back.
Facts come from config/candidate.md, the task from prompts/letter.md, the style from prompts/letter_style.md.
"""
import re
import subprocess
import sys
import time

import hirify_collect
import llm
import settings
from dashboard import request

TIMEOUT = 300
POLL = 5
LANG_NAMES = {"en": "английский", "ru": "русский", "sk": "словацкий", "de": "немецкий", "cs": "чешский", "ka": "грузинский"}


def build_prompt(job):
    letter = job["letter"]
    wish = f"Пожелание самого кандидата к этому письму (ему следуй): {letter['wish']}" if letter.get("wish") else ""
    previous = ""
    if job.get("previous_letters"):
        previous = "Прежние письма в эту компанию (не повторяй их формулировки):\n" + "\n---\n".join(
            f"[{p['title']}, {p['lang']}]\n{p['body']}" for p in job["previous_letters"])
    task = settings.prompt("letter", lang=LANG_NAMES.get(letter["lang"], letter["lang"]),
                           style=settings.prompt("letter_style").strip(), wish=wish, previous=previous)
    return settings.read("candidate.md").strip() + "\n\n" + re.sub(r"\n{3,}", "\n\n", task)


def vacancy_input(app):
    contact = app.get("contact") or {}
    return {"company": app["company"], "title": app["title"], "url": app.get("url"), "source": app.get("platform"),
            "location": app.get("location"), "work_format": app.get("work_format"), "salary": app.get("salary"),
            "contact": {k: contact.get(k) for k in ("name", "role")} if contact else None,
            "description": app.get("vacancy_text") or ""}


def clean(text):
    return re.sub(r"^```[a-z]*\n|\n```$", "", text.strip()).strip()


def vacancy_text(app):
    """A Hirify vacancy can be fetched by its id; any other text must be pasted on the application page."""
    vid = str(app.get("vacancy_id") or "")
    if app.get("vacancy_text") or not re.fullmatch(r"\d{1,12}", vid) or not hirify_collect.enabled():
        return app.get("vacancy_text") or ""
    try:
        data = hirify_collect.api(f"/vacancies/{vid}")["data"]
        text = data.get("description") or data.get("text") or ""
        if text:
            request("PATCH", f"/api/jobs/applications/{app['id']}", {"vacancy_text": text})
        return text
    except Exception as exc:  # noqa: BLE001  the letter can still be written from the title
        print(f"hirify fetch failed for {vid}: {exc}", file=sys.stderr)
        return ""


def write_letter(job):
    body = clean(llm.ask(build_prompt(job), vacancy_input(job["application"]), timeout=TIMEOUT))
    if len(body) < 40:
        raise RuntimeError("модель вернула пустое письмо")
    return body


def handle(job):
    lid = job["letter"]["id"]
    job["application"]["vacancy_text"] = vacancy_text(job["application"])
    try:
        body = write_letter(job)
    except subprocess.TimeoutExpired:
        request("POST", f"/api/jobs/queue/{lid}/failed", {"error": f"Модель не уложилась в {TIMEOUT} с"})
        return "failed"
    except Exception as exc:  # noqa: BLE001  the reason is shown on the letter card
        request("POST", f"/api/jobs/queue/{lid}/failed", {"error": str(exc)[:400]})
        return "failed"
    request("POST", f"/api/jobs/queue/{lid}/done", {"body": body})
    return "done"


def once():
    job = request("POST", "/api/jobs/queue/claim")
    if not job:
        return None
    result = handle(job)
    print(f"letter {job['letter']['id']} ({job['application']['company']}): {result}", flush=True)
    return result


def main():
    while True:
        try:
            while once():
                pass
        except (OSError, ValueError) as exc:
            print(f"dashboard unavailable: {exc}", file=sys.stderr, flush=True)
            time.sleep(30)
        time.sleep(POLL)


if __name__ == "__main__":
    main()
