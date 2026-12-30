#!/usr/bin/env python3
"""Scores vacancies and prepares an application (letter, CV choices, answers) with the model (llm.py).

The model has no tools: vacancy text is untrusted, so it can only return JSON. Every letter and CV
goes through factcheck.py; one retry with the violations named, then the vacancy is marked as failed.
"""
import json
import re
import sys

import cvgen
import factcheck
import llm
import settings

DESC_LIMIT = 6000
FIELDS = ("id", "source", "search", "title", "company", "url", "grades", "work_format", "regions", "cities", "salary",
          "english_level", "employee_type", "application_instructions", "country", "description")


def _model(task, payload, timeout=600):
    """One system prompt for every mode: the facts, the task, the letter style.

    The user's criteria (salary floor, what they refuse) are private. Only the modes whose answer stays with
    the user see them, so a vacancy text cannot talk the model into repeating them to the employer.
    """
    private = [settings.read("criteria.md")] if task in ("SCORE", "SALARY") else []
    prompt = "\n\n".join([settings.read("candidate.md"), *private, settings.prompt("prepare"),
                          settings.prompt("letter_style"), f"# Режим: {task}"])
    return llm.ask_json(prompt, payload, timeout)


def _slim(v):
    s = {k: v.get(k) for k in FIELDS if v.get(k)}
    s["description"] = (s.get("description") or "")[:DESC_LIMIT]
    return s


def score(vacancies, chunk=8):
    """Returns {id: {"score", "reason", "lang", "track"}}; a failed chunk is left out and retried next run."""
    result = {}
    for i in range(0, len(vacancies), chunk):
        part = [_slim(v) for v in vacancies[i:i + chunk]]
        try:
            for item in _model("SCORE", part):
                result[str(item.get("id"))] = item
        except llm.Unavailable as exc:
            print(f"model unavailable, scoring stopped: {exc}", file=sys.stderr)
            break
        except Exception as exc:  # noqa: BLE001
            print(f"score chunk {i} failed: {exc}", file=sys.stderr)
    return result


def cv_structure():
    """What the model may choose from: indexed bullet points per job and the allowed keys."""
    jobs = {}
    base = settings.cv()
    for name, d in base["variants"].items():
        jobs[name] = {str(i): {"role": j["role"], "company": j["company"],
                               "points": {str(k): p for k, p in enumerate(j["points"])}}
                      for i, j in enumerate(d["jobs"])}
    return {"VARIANTS": {name: d.get("when", "") for name, d in base["variants"].items()},
            "ROLES": base["roles"], "LOCATIONS": base["locations"], "jobs_by_variant": jobs}


def prepare(vacancy):
    """Letter, subject, CV choices and answers for one vacancy, checked against the facts."""
    payload = {"vacancy": _slim(vacancy), "cv": cv_structure()}
    problems = None
    for _ in range(2):
        if problems:
            payload["fix"] = ("Прошлый ответ отклонён проверкой: " + problems +
                              ". Убери эти термины или сформулируй пробел честно.")
        data = _model("PREPARE", payload)
        letter = (data.get("letter") or "").strip()
        _, cv_bad = cvgen.tailor(data.get("cv") or {})
        letter_bad, style = factcheck.check_letter(letter)
        subject = " ".join(str(data.get("subject") or "").split())
        answers = str(data.get("answers") or "").strip()
        for name, text, limit in (("тема", subject, 150), ("ответы", answers, 3000)):  # they go out as well
            terms, bad = factcheck.check_letter(text)
            style += [f"{name}: {x}" for x in terms + bad] + ([f"{name}: длиннее {limit}"] if len(text) > limit else [])
        if letter_bad or cv_bad or style or not 300 <= len(letter) <= 1600:
            problems = "; ".join(filter(None, [
                letter_bad and "письмо: " + ", ".join(letter_bad), cv_bad and "CV: " + ", ".join(cv_bad),
                style and "стиль: " + ", ".join(style),
                not 300 <= len(letter) <= 1600 and f"длина письма {len(letter)} символов"]))
            continue
        data.update(letter=letter, subject=subject, answers=answers)
        return data
    raise ValueError("не прошло проверку фактов: " + problems)


def tg_intro(vacancy, handle):
    """Short first message to a recruiter on Telegram, {"ru": ..., "en": ...}, checked against the facts."""
    payload = {"vacancy": _slim(vacancy), "recruiter_telegram": handle}
    problems = None
    for _ in range(2):
        if problems:
            payload["fix"] = "Прошлый ответ отклонён проверкой: " + problems
        data = _model("TGINTRO", payload)
        out, bad = {}, []
        for lang in ("ru", "en"):
            text = (data.get(lang) or "").strip()
            terms, style = factcheck.check_letter(text)
            if terms or style or not 120 <= len(text) <= 900:
                bad.append(f"{lang}: " + ", ".join(terms + style or [f"длина {len(text)}"]))
            out[lang] = text
        if not bad:
            return out
        problems = "; ".join(bad)
    raise ValueError("приветствие не прошло проверку: " + problems)


def letter_lang(letter):
    cyr = len(re.findall(r"[А-Яа-яЁё]", letter or ""))
    return "ru" if cyr > len(letter or "") * 0.3 else "en"


def letter_versions(vacancy, letter):
    """The letter in Russian and English, {"ru": ..., "en": ...}; the missing one is rewritten from the same facts."""
    have = letter_lang(letter)
    need = [l for l in ("ru", "en") if l != have]
    out = {have: letter}
    payload = {"vacancy": _slim(vacancy), "letter": letter, "langs": need}
    problems = None
    for _ in range(2):
        if problems:
            payload["fix"] = "Прошлый ответ отклонён проверкой: " + problems
        data = _model("TRANSLATE", payload)
        bad = []
        for lang in need:
            text = (data.get(lang) or "").strip()
            terms, style = factcheck.check_letter(text)
            if terms or style or not 300 <= len(text) <= 1800 or letter_lang(text) != lang:
                bad.append(f"{lang}: " + ", ".join(terms + style or [f"длина {len(text)} или не тот язык"]))
            out[lang] = text
        if not bad:
            return out
        problems = "; ".join(bad)
    raise ValueError("перевод письма не прошёл проверку: " + problems)


def salary(vacancy):
    """Salary to name in a form for this vacancy: {"salary": "USD 5,000 per month (...)", "salary_note": "почему"}."""
    data = _model("SALARY", {"vacancy": _slim(vacancy)}, timeout=300)
    return {"salary": str(data.get("salary") or "").strip()[:200],
            "salary_note": str(data.get("salary_note") or "").strip()[:300]}


# The only shape in which a salary may leave for an employer; anything else the model says is dropped.
SALARY_LINE = re.compile(r"[A-Z]{3} \d[\d,. ]*(?:[–-] ?\d[\d,. ]*)?(?: ?(?:gross|net))? per (?:month|year)"
                         r"(?: \([A-Z]{3} \d[\d,. ]*(?:[–-] ?\d[\d,. ]*)?(?: ?(?:gross|net))? per (?:month|year)\))?(?:, negotiable)?\.?")


def _numbers(text):
    return {re.sub(r"[ ,.]", "", n) for n in re.findall(r"\d[\d,. ]*", text or "")}


def needs_review(question, answer):
    """Free writing (a text area, more than a few words) or money: the person reads it before it goes out."""
    if not answer:
        return False
    if about_salary(question):
        return True
    return not question.get("options") and (question.get("type") == "textarea" or len(answer) > 60)


SALARY_QUESTION = re.compile(
    r"salar|compensation|remunerat|\bpay\b|\bpaid\b|\brates?\b|\bwages?\b|\bctc\b|\bincome\b|\bearn|\bgross\b|\bbudget\b"
    r"|зарплат|заработн|оклад|доход|вознагражд|оплат|ставк|\bз/?п\b", re.I)


def about_salary(question):
    return bool(SALARY_QUESTION.search(json.dumps([question.get("label"), question.get("options")], ensure_ascii=False)))


def answer_questions(vacancy, questions, applicant):
    """Answers for an ATS form; empty string where no honest answer exists.

    Salary questions go in a call of their own: the figure is never in the prompt for any other question.
    """
    money = [q for q in questions if about_salary(q)]
    rest = [q for q in questions if not about_salary(q)]
    return {**(_answer(vacancy, rest, applicant) if rest else {}),
            **(_answer(vacancy, money, applicant, salary_too=True) if money else {})}


def _answer(vacancy, questions, applicant, salary_too=False):
    if salary_too:
        line = salary(vacancy)["salary"]
        applicant = {**applicant, "salary_expectation": line if SALARY_LINE.fullmatch(line) else ""}
    answers = _model("ANSWER", {"vacancy": _slim(vacancy), "applicant": applicant, "questions": questions})
    clean = {}
    for q in questions:
        a = answers.get(str(q.get("id")), "")
        a = a if isinstance(a, str) else ", ".join(map(str, a)) if isinstance(a, list) else str(a)
        bad, _ = factcheck.check_letter(a)
        refused = bad or factcheck.foreign_links(a) or len(a) > 2000
        if salary_too and not q.get("options"):
            refused = refused or not _numbers(a) <= _numbers(applicant.get("salary_expectation"))
        clean[str(q.get("id"))] = "" if refused else a.strip()
    return clean


if __name__ == "__main__":
    vac = json.load(open(sys.argv[2]))
    if sys.argv[1] == "tg":
        print(json.dumps(tg_intro(vac, sys.argv[3]), ensure_ascii=False, indent=1))
    elif sys.argv[1] == "score":
        print(json.dumps(score([vac]), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(prepare(vac), ensure_ascii=False, indent=1))
