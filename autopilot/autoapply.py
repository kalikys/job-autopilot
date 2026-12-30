#!/usr/bin/env python3
"""The autopilot: score, tailor the CV, write the letter, then send it or hand it over.

stdin: the JSON of collect.py. AUTOPILOT_MODE=review (default) prepares everything and leaves the sending to
the person: the vacancy waits on the dashboard with its CV and letter. AUTOPILOT_MODE=auto also sends:
Hirify apply (vacancy hosted on Hirify), an ATS form (Greenhouse, Lever, Ashby), e-mail; everything else
still goes to the manual queue. Threshold and limits: [limits] in config/profile.toml.
Stop switch: data/autopilot/autoapply-paused (bot /pause, /resume). DRY_RUN=1 sends nothing.
The destination of an application comes only from Hirify reveal or the board's own link, never from
vacancy text. Ledger: data/autopilot/autoapply.json, one record per vacancy, so nothing is sent twice.
"""
import json
import os
import re
import sys
import time
import traceback
import urllib.error

import alive
import applications
import cvgen
import dashboard
import geo
import gmail
import hirify_collect
import llm
import prepare
import settings

DRY = settings.DRY
LEDGER = settings.state(f"autoapply{'-dry' if DRY else ''}.json")  # a test run must not block real applications
PAUSED = settings.state("autoapply-paused")
CV_DIR = settings.state("cv")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL_RE = re.compile(r"https?://[^\s\"'<>]+")
TG_RE = re.compile(r"(?:t\.me/|telegram\.me/|(?<![\w.])@)([A-Za-z][\w]{4,31})")
BARE_HANDLE = re.compile(r"@?([A-Za-z][A-Za-z0-9_]{4,31})")


def tg_handle(detail):
    """Telegram handle of the recruiter in a manual item's destination ("pollid8", "@x", "t.me/x"), else None."""
    for part in (detail or "").split(" · "):
        part = part.strip()
        m = TG_RE.search(part) if not part.startswith("http") or "t.me/" in part else None
        m = m or BARE_HANDLE.fullmatch(part)
        if m:
            return m.group(1)
    return None


def add_letter_versions(rec, vacancy):
    """Manual items: the cover letter in Russian and English, the person picks one."""
    if not rec.get("letter"):
        return
    if (rec.get("letters") or {}).get("source") != rec["letter"]:
        try:
            rec["letters"] = {"source": rec["letter"], **prepare.letter_versions(vacancy, rec["letter"])}
        except Exception as exc:  # noqa: BLE001
            log(rec.get("company"), "letter versions failed:", str(exc)[:200])
            return
    vid = str(vacancy.get("id"))
    for lang in ("ru", "en"):  # a PDF per language, picked by the language switch on the dashboard
        text = rec["letters"].get(lang)
        if text and not os.path.isfile(rec.get(f"letter_pdf_{lang}") or ""):
            try:
                rec[f"letter_pdf_{lang}"] = cvgen.build_letter(
                    text, vacancy.get("company"), vacancy.get("title"),
                    f"{CV_DIR}/{vid}/{cvgen.file_name('Cover-Letter', vacancy.get('company'), lang)}", lang)
            except Exception as exc:  # noqa: BLE001
                log(rec.get("company"), f"letter pdf {lang} failed:", str(exc)[:200])


def add_salary(rec, vacancy):
    """Manual items: what to name if the form asks for salary expectations."""
    if rec.get("salary"):
        return
    try:
        rec.update(prepare.salary({**vacancy, "country": vacancy.get("country") or rec.get("country")}))
    except Exception as exc:  # noqa: BLE001  a hint, not a blocker
        log(rec.get("company"), "salary hint failed:", str(exc)[:200])


def add_tg_intro(rec, vacancy):
    """For a Telegram contact: a short hello in Russian and English that the person sends."""
    handle = tg_handle(rec.get("detail"))
    if not handle or rec.get("tg_intro"):
        return
    try:
        rec["tg_intro"] = {"handle": handle, **prepare.tg_intro(vacancy, handle)}
    except Exception as exc:  # noqa: BLE001  the letter is still there; the hello can be made later
        log(rec.get("company"), "tg intro failed:", str(exc)[:200])


def limit(name, default):
    return settings.section("limits").get(name, default)


def log(*args):
    print(time.strftime("%H:%M:%S"), *args, file=sys.stderr, flush=True)


def load_ledger():
    try:
        with open(LEDGER) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_ledger(ledger):
    with open(LEDGER + ".tmp", "w") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=1)
    os.replace(LEDGER + ".tmp", LEDGER)


def prepared_today(ledger):
    """Applications with a letter made today, sent or handed over: the daily limit counts work, not luck."""
    today = time.strftime("%Y-%m-%d")
    return sum(1 for r in ledger.values()
               if r.get("status") in ("sent", "manual") and r.get("letter") and r.get("date") == today)


def applicant():
    """[person] of config/profile.toml, or None while the fields every form asks for are empty."""
    data = settings.person()
    return data if all(data.get(k) for k in ("first_name", "last_name", "email", "phone")) else None


def _norm_url(url):
    """Same vacancy = same host and path; query strings (utm, gh_src) and trailing slashes do not count."""
    m = re.match(r"https?://(?:www\.)?([^/?#]+)([^?#]*)", (url or "").strip().lower())
    if not m:
        return ""
    path = re.sub(r"/(external_response|apply|application)/?$", "", m.group(2).rstrip("/"))
    return m.group(1) + path


def _norm_text(text):
    return re.sub(r"[^a-z0-9а-я]+", " ", (text or "").lower()).strip()


def known_applications():
    """Every application already made, by hand or not: the dashboard pool plus the local log."""
    pool = []
    try:
        pool += [a for a in dashboard.request("GET", "/api/jobs/applications", timeout=10) if a.get("status") != "draft"]
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"dashboard unavailable, cannot check for duplicates: {exc}")
    pool += applications.load()
    return pool


def ledger_pool(ledger, vid):
    """Other ledger cards already sent or waiting for a manual application, shaped like pool entries."""
    out = []
    for k, r in (ledger or {}).items():
        if k == str(vid) or r.get("status") not in ("sent", "manual"):
            continue
        urls = [r.get("url")] + re.findall(r"https?://\S+", r.get("detail") or "")
        for u in urls or [None]:
            out.append({"company": r.get("company"), "title": r.get("title"), "url": u,
                        "date": r.get("date"), "channel": f"автопилот, {r.get('status')}"})
    return out


def duplicate_of(vacancy, urls=(), pool=None):
    """The application this vacancy duplicates (dict) or None. Raises when the pool cannot be read."""
    pool = known_applications() if pool is None else pool
    mine = {u for u in (_norm_url(x) for x in [vacancy.get("url"), *urls]) if u}
    vid = str(vacancy.get("id"))
    company, title = _norm_text(vacancy.get("company")), _norm_text(vacancy.get("title"))
    for a in pool:
        if str(a.get("vacancy_id") or "") == vid and a.get("uid") != f"autopilot:{vid}":
            return a
        if _norm_url(a.get("url")) in mine:
            return a
        if company and title and _norm_text(a.get("company")) == company and _norm_text(a.get("title")) == title:
            return a
    return None


def destinations(reveal):
    """Contacts from a Hirify reveal answer: data.contacts = [{"type": url|email|telegram|linkedin, "value"}].

    The top-level `linkedin` field is the company page, not a way to apply, so it is ignored.
    """
    found = {"emails": [], "urls": [], "telegram": [], "linkedin": []}
    for c in (reveal or {}).get("contacts") or []:
        kind, value = (c.get("type") or "").lower(), (c.get("value") or "").strip()
        if not value:
            continue
        if kind == "email" or EMAIL_RE.fullmatch(value):
            found["emails"].append(value)
        elif kind == "telegram" or re.search(r"t\.me/|telegram\.me/", value) or value.startswith("@"):
            found["telegram"].append(value)
        elif kind == "linkedin" or "linkedin.com" in value or "lnkd.in" in value:
            found["linkedin"].append(value)
        elif URL_RE.match(value):
            found["urls"].append(value)
    return found


def email_body(prep, vacancy):
    body = prep["letter"]
    if prep.get("answers"):
        body += "\n\n" + prep["answers"].strip()
    return body


def apply_hirify(vacancy, prep):
    letter = prep["letter"] + (("\n\n" + prep["answers"].strip()) if prep.get("answers") else "")
    if DRY:
        return {"ok": True, "dry": True}
    res = hirify_collect.api(f"/vacancies/{vacancy['slug']}/apply", body={"cover_letter": letter})
    return {"ok": bool(res.get("ok", True)), "result": res.get("data")}


def ats_candidates(url):
    """Company career pages often wrap Greenhouse (?gh_jid=N); its embed form works without the board token."""
    m = re.search(r"[?&]gh_jid=(\d+)", url or "")
    return [url] + ([f"https://boards.greenhouse.io/embed/job_app?token={m.group(1)}"] if m else [])


def try_ats(url, vacancy, prep, pdf, person):
    import ats
    url = next((u for u in ats_candidates(url) if ats.detect(u)), url)
    if not ats.detect(url):
        return None
    if not person:
        return {"status": "needs_manual", "reason": "в config/profile.toml не заполнены имя, почта или телефон"}

    def answer_fn(questions):
        answers = prepare.answer_questions(vacancy, questions, person)
        if limit("review_answers", True):
            drafts = [f"{q.get('label')}\n{answers[str(q['id'])]}" for q in questions
                      if prepare.needs_review(q, answers.get(str(q["id"])))]
            if drafts:  # ats.apply turns this into needs_manual, nothing is submitted
                prep["form_drafts"] = "\n\n".join(drafts)
                raise ValueError("в форме есть вопросы о зарплате или с развёрнутым ответом, проверь черновики")
        return answers

    def code_fn(since_ts):
        return gmail.find_code(ats.detect(url) or "greenhouse", since_ts) if gmail.ready() else None
    return ats.apply(url, person, pdf, email_body(prep, vacancy), answer_fn, DRY, code_fn,
                     letter_pdf=prep.get("letter_pdf"))


def try_email(to, vacancy, prep, pdf):
    if not gmail.ready():
        return {"ok": False, "error": "почта не подключена"}
    return gmail.send(to, prep.get("subject") or f"{vacancy.get('title')}: {settings.person().get('full_name')}",
                       email_body(prep, vacancy), [pdf])


def track_on_hirify(vacancy, channel):
    if channel == "hirify" or vacancy.get("source", "hirify") != "hirify" or DRY or not vacancy.get("slug"):
        return
    try:
        hirify_collect.api("/applications/track", body={"slug": vacancy["slug"], "comment": f"autoapply: {channel}"})
    except Exception as exc:  # noqa: BLE001  the tracker is a mirror; the application already went out
        log("track failed", vacancy["id"], exc)


def route(vacancy, prep, pdf, person, ledger=None):
    """Sends the application. Returns (status, channel, detail)."""
    source = vacancy.get("source", "hirify")
    if settings.mode() == "review":  # nothing leaves the machine: the person sends it from the dashboard
        return "manual", "link", vacancy.get("url") or "ссылки нет"
    if prep.get("answers"):  # free-form answers to the employer's own questions: the person reads them first
        return "manual", "link", vacancy.get("url") or "ссылки нет"
    if source == "hirify" and vacancy.get("can_apply_directly"):
        res = apply_hirify(vacancy, prep)
        return ("sent" if res["ok"] else "failed"), "hirify", json.dumps(res, ensure_ascii=False)[:300]

    if source == "hirify" and DRY:
        return "manual", "reveal", "dry run: контакт не раскрывался"
    if source == "hirify":
        reveal = hirify_collect.api(f"/vacancies/{vacancy['id']}/reveal", body={})
        dest = destinations(reveal.get("data"))
        os.makedirs(settings.state("reveals"), exist_ok=True)
        with open(settings.state(f"reveals/{vacancy['id']}.json"), "w") as f:
            json.dump(reveal, f, ensure_ascii=False)
    else:
        dest = {"emails": [], "urls": [vacancy["url"]] if vacancy.get("url") else [], "telegram": [], "raw": None}

    if dest["urls"]:  # the employer's own link decides; an archived hirify card alone does not
        state, why = alive.verdict({"detail": " · ".join(dest["urls"]), "url": vacancy.get("url")})
        if state == "closed":
            return "skipped", "closed", f"Вакансия закрыта: {why}"
    dup = duplicate_of(vacancy, dest["urls"], known_applications() + ledger_pool(ledger, vacancy.get("id")))
    if dup:
        return "duplicate", "check", f"уже откликался: {dup.get('company')} — {dup.get('title')} ({dup.get('url')})"
    for url in dest["urls"]:
        res = try_ats(url, vacancy, prep, pdf, person)
        if res is None:
            continue
        if res["status"] == "submitted":
            return "sent", f"ats:{url.split('/')[2]}", url
        if res["status"] == "needs_manual" and DRY and res.get("reason") == "dry run":
            return "sent", f"ats:{url.split('/')[2]}", "dry run"
        if prep.get("form_drafts") or not dest["emails"]:
            return "manual", "ats", f"{url} · {res.get('reason')}"
    for to in dest["emails"][:1]:
        res = try_email(to, vacancy, prep, pdf)
        if res.get("ok"):
            return "sent", "email", to
        return "manual", "email", f"{to} · {res.get('error')}"
    where = dest["urls"][:1] + dest["telegram"][:1] + dest.get("linkedin", [])[:1]
    kind = "link" if dest["urls"] else "telegram" if dest["telegram"] else "linkedin" if dest.get("linkedin") else "?"
    return "manual", kind, " · ".join(where) or "контакт не найден"


def hands_off(vacancy):
    """Name of the hands-off company this vacancy belongs to (by company name or URL), else None."""
    where = " ".join(str(vacancy.get(k) or "") for k in ("company", "url", "apply_url"))
    found = settings.words(settings.section("limits").get("hands_off")).search(where)
    return found.group(0) if found else None


def run(collected):
    ledger = load_ledger()
    vacancies = {str(v["id"]): v for v in collected.get("new", [])}
    for vid in settings.load_state("unscored.json", []):  # the model was unavailable last time
        vacancies.setdefault(vid, settings.load_state(f"vacancies/{vid}.json", None))
    vacancies = [v for vid, v in vacancies.items() if v and vid not in ledger]
    if os.path.exists(PAUSED):
        log("paused; vacancies keep waiting in the ledger as 'queued'")
    today = time.strftime("%Y-%m-%d")
    for v in [v for v in vacancies if hands_off(v)]:
        ledger[str(v["id"])] = {
            "date": today, "score": None, "reason": f"{hands_off(v)}: только вручную", "title": v.get("title"),
            "company": v.get("company"), "url": v.get("url"), "source": v.get("source", "hirify"), "status": "skipped",
        }
        vacancies.remove(v)
    scores = prepare.score(vacancies) if vacancies else {}
    for v in vacancies:
        s = scores.get(str(v["id"]))
        if not s:
            continue  # scoring failed: stays in unscored.json for the next run
        # place and relocation priority from the vacancy data, with the evidence in the reason
        score, geo_note, _ = geo.adjust(s.get("score"), v)
        reason = s.get("reason") or ""
        if geo_note:
            reason = f"{reason} · {geo_note}"[:500]
        ledger[str(v["id"])] = {
            "date": today, "score": score, "reason": reason, "model_score": s.get("score"), "lang": s.get("lang"),
            "title": v.get("title"), "company": v.get("company"), "url": v.get("url"), "source": v.get("source", "hirify"),
            "status": "queued" if (score or 0) >= limit("threshold", 3) else "skipped",
            "country": (s.get("country") or "").strip(),
            "visa": (s.get("visa") or "").strip().lower(),
        }
    save_ledger(ledger)
    if not DRY:
        settings.save_state("unscored.json", [str(v["id"]) for v in vacancies if str(v["id"]) not in ledger])
    process_queue(ledger)


def load_vacancy(vid):
    path = settings.state(f"vacancies/{vid}.json")
    with open(path) as f:
        return json.load(f)


def process_queue(ledger=None):
    ledger = ledger or load_ledger()
    if os.path.exists(PAUSED):
        return
    person = applicant()
    queue = sorted((k for k, r in ledger.items() if r.get("status") == "queued"),
                   key=lambda k: (-(ledger[k].get("score") or 0), ledger[k].get("date") or ""))
    done = 0
    for vid in queue:
        if prepared_today(ledger) >= limit("per_day", 25) or done >= limit("per_run", 8):
            break
        rec = ledger[vid]
        try:
            vacancy = load_vacancy(vid)
            if hands_off({**vacancy, "url": vacancy.get("url") or rec.get("url")}):
                rec.update({"status": "skipped", "reason": f"{hands_off(vacancy) or 'hands-off'}: только вручную",
                            "at": settings.now()})
                save_ledger(ledger)
                log(vid, "hands-off company, skipped")
                continue
            # closed postings used to reach the manual queue; check before any work is spent
            if vacancy.get("source", "hirify") != "hirify":
                state, why = alive.verdict({"url": vacancy.get("url") or rec.get("url")})
                if state == "closed":
                    rec.update({"status": "skipped", "reason": f"Вакансия закрыта: {why}"[:300],
                                "at": settings.now()})
                    save_ledger(ledger)
                    log(vid, "closed before prepare:", why)
                    continue
            dup = duplicate_of(vacancy, pool=known_applications() + ledger_pool(ledger, vid))
            if dup:
                rec.update({"status": "duplicate", "detail": f"уже откликался: {dup.get('company')} — {dup.get('title')} "
                            f"({dup.get('applied_at') or dup.get('date')}, {dup.get('platform') or dup.get('channel')})",
                            "at": settings.now()})
                save_ledger(ledger)
                log(vid, "duplicate", rec["detail"])
                continue
            prep = prepare.prepare(vacancy)
            cv_name = cvgen.file_name("CV", vacancy.get("company"))
            letter_name = cvgen.file_name("Cover-Letter", vacancy.get("company"))
            pdf = cvgen.build(prep.get("cv") or {}, f"{CV_DIR}/{vid}/{cv_name}")
            letter_pdf = cvgen.build_letter(prep["letter"], vacancy.get("company"), vacancy.get("title"),
                                            f"{CV_DIR}/{vid}/{letter_name}")
            prep["letter_pdf"] = letter_pdf
            rec.update({"letter": prep["letter"], "subject": prep.get("subject"), "answers": prep.get("answers"),
                        "cv": pdf, "letter_pdf": letter_pdf})
            status, channel, detail = route(vacancy, prep, pdf, person, ledger)
            rec["answers"] = "\n\n".join(filter(None, [prep.get("answers"), prep.get("form_drafts")]))
        except urllib.error.HTTPError as exc:
            body = exc.read()[:400].decode(errors="replace")
            status, channel, detail = "failed", "hirify", f"HTTP {exc.code}: {body}"
            if "action_required" in body or exc.code == 429:
                rec.update({"status": "queued", "error": detail})
                save_ledger(ledger)
                log("stopping:", detail)
                break
        except llm.Unavailable as exc:
            # usage limit or outage: nothing is wrong with the vacancy, try it again next run
            rec.update({"status": "queued", "error": str(exc)[:200]})
            save_ledger(ledger)
            log("model unavailable, queue waits for the next run:", str(exc)[:200])
            break
        except Exception as exc:  # noqa: BLE001  one broken vacancy must not stop the queue
            status, channel, detail = "failed", rec.get("channel") or "?", f"{type(exc).__name__}: {exc}"[:400]
            log(traceback.format_exc()[-800:])
        rec.update({"status": status, "channel": channel, "detail": detail, "date": time.strftime("%Y-%m-%d"),
                    "at": settings.now()})
        if channel == "closed":
            rec["reason"] = detail[:300]
        if status == "manual":
            add_tg_intro(rec, load_vacancy(vid))
            add_letter_versions(rec, load_vacancy(vid))
            add_salary(rec, load_vacancy(vid))
        done += 1  # every prepared application costs model tokens, sent or not
        if status == "sent":
            if not DRY:
                applications.add(rec.get("company") or "?", rec.get("title") or "?",
                                 f"{channel} (автопилот)", url=rec.get("url"), vacancy_id=vid,
                                 source=rec.get("source"), note=f"score {rec.get('score')}: {detail}"[:200])
                track_on_hirify(load_vacancy(vid), channel)
        save_ledger(ledger)
        log(vid, status, channel, detail[:120])


def backfill(days):
    """Archived vacancies of the last `days` days that never reached the ledger."""
    ledger = load_ledger()
    applied = {str(r.get("vacancy_id")) for r in applications.load() if r.get("vacancy_id")}
    cutoff = time.time() - days * 86400
    folder = settings.state("vacancies")
    new = []
    for name in os.listdir(folder):
        vid = name[:-5]
        path = os.path.join(folder, name)
        if (name.endswith(".json") and os.path.getmtime(path) >= cutoff and vid not in ledger
                and vid not in applied):
            new.append(load_vacancy(vid))
    log(f"backfill: {len(new)} archived vacancies")
    run({"new": new})


def main(collected=None):
    """collected: the result of the collectors; None works through the queue only."""
    if collected is None:
        process_queue()
    else:
        run(collected)


if __name__ == "__main__":
    if sys.argv[1:2] == ["backfill"]:
        backfill(int(sys.argv[2]))
    else:
        main()
