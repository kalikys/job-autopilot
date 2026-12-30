"""Builds the CV and the cover letter as PDF, tailored to one vacancy, from facts only.

Base content: config/cv.json. The model may only choose and reorder what is already there, and rewrite the
summary; factcheck.py rejects any added technology the facts do not mention. The PDF keeps real text, so ATS
parsers read it. Try it: python cvgen.py  -> data/autopilot/cv/test.pdf
"""
import copy
import datetime
import html
import os
import re
import unicodedata

import factcheck
import settings

CV_CSS = """
@page { size: A4; margin: 14mm 15mm 14mm; }
* { box-sizing: border-box; }
body { margin: 0; font: 9.6pt/1.42 Inter, "Helvetica Neue", Arial, sans-serif; color: #1f2937; }
h1 { margin: 0; font-size: 21pt; letter-spacing: -0.02em; color: #111827; }
.role { margin: 2px 0 0; font-size: 11.5pt; font-weight: 600; color: #0f766e; }
.meta { margin: 6px 0 0; color: #4b5563; font-size: 9pt; }
.meta a { color: #1d4ed8; text-decoration: none; }
.meta span + span::before { content: "·"; margin: 0 6px; color: #9ca3af; }
h2 { margin: 14px 0 6px; padding-bottom: 3px; border-bottom: 1px solid #d1d5db; font-size: 10.5pt;
     text-transform: uppercase; letter-spacing: 0.06em; color: #111827; }
p { margin: 0 0 5px; }
.job { margin: 0 0 9px; break-inside: avoid; }
.job__head { display: flex; justify-content: space-between; gap: 12px; }
.job__role { font-weight: 700; color: #111827; }
.job__company { color: #0f766e; font-weight: 600; }
.job__period { color: #6b7280; font-style: italic; white-space: nowrap; padding-right: 2px; }
ul { margin: 3px 0 3px; padding-left: 15px; }
li { margin: 1.5px 0; }
.stack { color: #4b5563; font-size: 8.8pt; }
.stack b { color: #374151; }
.degree { font-weight: 700; color: #111827; }
.note { color: #4b5563; }
.skills { display: grid; grid-template-columns: 150px 1fr; gap: 2px 10px; }
.skills dt { font-weight: 600; color: #374151; }
.skills dd { margin: 0; }
.keep { break-inside: avoid; }
"""


def esc(s):
    return html.escape(str(s or ""), quote=True)


def tailor(overrides):
    """Applies the model's choices to a copy of the base CV. Returns (data, violations)."""
    base = settings.cv()
    variants = base["variants"]
    name = overrides.get("variant") if overrides.get("variant") in variants else next(iter(variants))
    d = copy.deepcopy(variants[name])
    added = []
    if overrides.get("role") in base["roles"]:
        d["role"] = base["roles"][overrides["role"]]
    if overrides.get("location") in base["locations"]:
        d["location"] = base["locations"][overrides["location"]]
    summary = [p.strip() for p in overrides.get("summary") or [] if isinstance(p, str) and p.strip()]
    if summary:
        d["summary"] = summary[:3]
        added += d["summary"]
    for i, order in (overrides.get("bullet_order") or {}).items():
        try:
            job = d["jobs"][int(i)]
            picked = [job["points"][int(k)] for k in order if 0 <= int(k) < len(job["points"])]
        except (ValueError, IndexError, TypeError):
            continue
        if picked:
            job["points"] = list(dict.fromkeys(picked))
    keywords = [k.strip() for k in overrides.get("keywords") or [] if isinstance(k, str) and k.strip()][:14]
    if keywords:
        line = ", ".join(keywords)
        added.append(line)
        # Shown first in the skills block: ATS scanners weight an explicit skills line.
        d["skills"] = {d["headings"].get("key_skills", "Key skills"): line, **d["skills"]}
    return d, factcheck.check_cv(added)


def contacts():
    """(text, link) pairs for the CV header, from [person] in config/profile.toml."""
    p = settings.person()
    bare = lambda u: re.sub(r"^https?://(www\.)?|/$", "", u)  # noqa: E731
    out = [(p["email"], "mailto:" + p["email"])] if p.get("email") else []
    if p.get("telegram"):
        out.append(("Telegram " + p["telegram"], "https://t.me/" + p["telegram"].lstrip("@")))
    if p.get("linkedin"):
        out.append(("LinkedIn", p["linkedin"]))
    return out + [(bare(p[k]), p[k]) for k in ("github", "website") if p.get(k)]


def _list(points):
    return f"<ul>{''.join(f'<li>{esc(p)}</li>' for p in points)}</ul>" if points else ""


def render(d):
    h, person = d["headings"], settings.person()
    name = person.get("full_name_ru") if d.get("lang") == "ru" else None
    name = name or person.get("full_name")
    meta = f"<span>{esc(d['location'])}</span>" + "".join(
        f'<span><a href="{esc(u)}">{esc(t)}</a></span>' for t, u in contacts())
    jobs = []
    for j in d["jobs"]:
        intro = f"<p>{esc(j['intro'])}</p>" if j.get("intro") else ""
        stack = f'<p class="stack"><b>{esc(h["stack"])}:</b> {esc(j["stack"])}</p>' if j.get("stack") else ""
        jobs.append(f'<div class="job"><div class="job__head"><div><span class="job__role">{esc(j["role"])}</span>, '
                    f'<span class="job__company">{esc(j["company"])}</span></div>'
                    f'<span class="job__period">{esc(j["period"])}</span></div>{intro}{_list(j["points"])}{stack}</div>')
    education = "".join(f'<p><span class="degree">{esc(e["degree"])}</span><br><span class="note">{esc(e.get("note"))}'
                        f'</span></p>{_list(e.get("points"))}' for e in d.get("education") or [])
    skills = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in d["skills"].items())
    keep = lambda title, body: f'<div class="keep"><h2>{esc(title)}</h2>{body}</div>' if body else ""  # noqa: E731
    return f"""<!doctype html>
<html lang="{esc(d.get('lang', 'en'))}"><head><meta charset="utf-8"><title>{esc(name)}, CV</title>
<style>{CV_CSS}</style></head><body>
<h1>{esc(name)}</h1><p class="role">{esc(d['role'])}</p><p class="meta">{meta}</p>
<h2>{esc(h['summary'])}</h2>{''.join(f'<p>{esc(p)}</p>' for p in d['summary'])}
<h2>{esc(h['experience'])}</h2>{''.join(jobs)}
{keep(h['education'], education)}
{keep(h['skills'], f'<dl class="skills">{skills}</dl>')}
{keep(h['projects'], _list(d.get('projects')))}
{keep(h['languages'], f"<p>{esc(d.get('languages'))}</p>" if d.get('languages') else '')}
</body></html>"""


def slug(text, default):
    """'Institute of Free Technology' -> 'Institute-of-Free-Technology' for file names employers see."""
    ascii_name = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "-", ascii_name).strip("-")[:40] or default


def file_name(kind, company, lang=None):
    """Alex-Ivanov-CV-Acme.pdf, Alex-Ivanov-Cover-Letter-Acme-RU.pdf"""
    parts = [slug(settings.person().get("full_name"), "Candidate"), kind, slug(company, "Company")]
    return "-".join(parts + ([lang.upper()] if lang else [])) + ".pdf"


RU_MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
             "ноября", "декабря")


LETTER_CSS = """
@page { size: A4; margin: 22mm 22mm 20mm; }
body { margin: 0; font: 10.5pt/1.55 Inter, "Helvetica Neue", Arial, sans-serif; color: #1f2937; }
h1 { margin: 0; font-size: 18pt; letter-spacing: -0.02em; color: #111827; }
.role { margin: 2px 0 0; font-size: 10.5pt; font-weight: 600; color: #0f766e; }
.meta { margin: 6px 0 0; color: #4b5563; font-size: 9pt; }
.meta span + span::before { content: "·"; margin: 0 6px; color: #9ca3af; }
hr { border: 0; border-top: 1px solid #d1d5db; margin: 14px 0 18px; }
.to { color: #4b5563; margin: 0 0 16px; }
p { margin: 0 0 11px; }
.sign { margin-top: 18px; }
"""


def render_letter(letter, company, title, lang="en"):
    p = settings.person()
    lines = letter.strip().splitlines()
    signature = (p.get("signature") or "").strip()
    if signature and lines and lines[-1].strip() == signature:
        lines = lines[:-1]  # the header already has the links
    paras = "".join(f"<p>{esc(x.strip()).replace(chr(10), '<br>')}</p>"
                    for x in "\n".join(lines).strip().split("\n\n") if x.strip())
    place = (p.get("location_ru") if lang == "ru" else None) or p.get("location")
    meta = "".join(f"<span>{esc(c)}</span>" for c in (p.get("email"), p.get("phone"), place, signature) if c)
    today = datetime.date.today()
    date = f"{today.day} {RU_MONTHS[today.month - 1]} {today.year}" if lang == "ru" else today.strftime("%d %B %Y")
    name = (p.get("full_name_ru") if lang == "ru" else None) or p.get("full_name")
    role = "Сопроводительное письмо" if lang == "ru" else "Cover letter"
    to = esc(" · ".join(x for x in (company, title) if x))
    return (f"<!doctype html><html lang='{esc(lang)}'><head><meta charset='utf-8'><style>{LETTER_CSS}</style></head><body>"
            f"<h1>{esc(name)}</h1><p class='role'>{role}</p><p class='meta'>{meta}</p><hr>"
            f"<p class='to'>{to}<br>{date}</p>{paras}</body></html>")


def _print_pdf(page, out_path):
    from playwright.sync_api import sync_playwright
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            tab = browser.new_page()
            tab.set_content(page, wait_until="load", timeout=20000)
            tab.pdf(path=out_path, format="A4", print_background=True)
        finally:
            browser.close()
    return out_path


def build_letter(letter, company, title, out_path, lang="en"):
    return _print_pdf(render_letter(letter, company, title, lang), out_path)


def build(overrides, out_path):
    d, violations = tailor(overrides)
    if violations:
        raise ValueError("CV names technologies outside the facts: " + ", ".join(violations))
    return _print_pdf(render(d), out_path)


if __name__ == "__main__":
    print(build({}, os.path.join(settings.STATE, "cv", "test.pdf")))
