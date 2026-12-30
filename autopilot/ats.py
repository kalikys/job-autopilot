#!/usr/bin/env python3
"""Fills and submits application forms on Greenhouse, Lever and Ashby with headless Chromium.

Called by autoapply.py for vacancies whose apply link (from hirify reveal or a job board's `url`)
points at one of these ATS. Contract:

    detect(url) -> "greenhouse" | "lever" | "ashby" | None
    apply(url, applicant, cv_path, letter, answer_fn, dry) -> {"status", "reason", "screenshot", "answers"}

status is "submitted" only when the ATS showed its confirmation. Anything that needs a person
(a visible captcha, a login wall, a required field we cannot fill) returns "needs_manual" and
nothing is sent. dry=True fills the form, takes a screenshot and never clicks submit.

Form pages are untrusted: the code only types into form controls and never follows links.
Standard fields come from `applicant` ([person] in config/profile.toml; salary questions go to answer_fn
and follow config/criteria.md); demographic (EEO) questions get
the "decline" option; required consent checkboxes are ticked; every other question goes to
answer_fn once, as a list of {"id", "label", "type", "options", "required"}.
"""
import difflib
import os
import re
import time
import urllib.parse

import settings

SHOTS = os.path.join(settings.STATE, "ats")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/141.0.0.0 Safari/537.36")
NAV_TIMEOUT = 45_000
CONFIRM_WAIT = 25  # seconds to wait for the ATS confirmation after submit

ATS = {
    "greenhouse": {
        "containers": ".field-wrapper, fieldset, #application_form .field, div[role=group]",
        "titles": "legend, label[id$='-label'], [id^='upload-label-'], label",
        "submit": "form button[type=submit], #submit_app, button:has-text('Submit application')",
    },
    "lever": {
        "containers": "li.application-question, .application-additional",
        "titles": ".application-label, label > div:first-child, div > div > div:first-child",
        "submit": "#btn-submit, button[data-qa='btn-submit'], button:has-text('Submit application')",
    },
    "ashby": {
        "containers": ".ashby-application-form-field-entry, fieldset, div[data-field-path]",
        "titles": ".ashby-application-form-question-title, label",
        "submit": "button.ashby-application-form-submit-button, button:has-text('Submit Application')",
    },
}

CONFIRM_TEXT = re.compile(
    r"thank you for (applying|your application|your interest)|application (has been |was )?(successfully )?"
    r"(submitted|received)|we('ve| have) received your application|successfully submitted|thanks for applying",
    re.I)
CONFIRM_URL = re.compile(r"confirmation|/thanks|thank[-_]you|/submitted|application_confirmation", re.I)
ERROR_TEXT = re.compile(r"needs corrections|please (fix|complete|fill)|this field is required|is required|"
                        r"invalid|error submitting|something went wrong", re.I)

EEO = re.compile(r"\b(gender|sex\b|race|racial|ethnic|hispanic|latin[oax]|veteran|disabilit|sexual orientation|"
                 r"transgender|pronoun|lgbt|age\b|date of birth)", re.I)
DECLINE = re.compile(r"decline|don.?t wish|do not wish|prefer not|not to (say|disclose|answer|self)|choose not|"
                     r"rather not|don.?t want to|i do not want|not disclose|no answer", re.I)
CONSENT = re.compile(r"privacy|consent|agree|acknowledg|terms|gdpr|personal data|data protection|certify|"
                     r"confirm that|accurate", re.I)

# Standard fields: (key, label pattern). First match wins, so the specific names come first.
STANDARD = [
    ("resume", re.compile(r"\b(resume|résumé|cv)\b", re.I)),
    ("cover_letter", re.compile(r"cover letter|motivation letter|additional information", re.I)),
    ("first_name", re.compile(r"first name|given name|preferred (first )?name|^first$", re.I)),
    ("last_name", re.compile(r"last name|surname|family name", re.I)),
    ("full_name", re.compile(r"^\s*(full )?name\s*[*✱]?\s*$|full name|your name", re.I)),
    ("email", re.compile(r"e-?mail", re.I)),
    ("phone_country", re.compile(r"^\s*country\s*[*✱]?\s*$", re.I)),
    ("phone", re.compile(r"phone|mobile|telephone", re.I)),
    ("location", re.compile(r"^\s*(current )?(location|city)\b|where are you (currently )?(based|located)|"
                            r"location \(city", re.I)),
    ("linkedin", re.compile(r"linkedin", re.I)),
    ("github", re.compile(r"github", re.I)),
    ("website", re.compile(r"website|portfolio|personal site|blog", re.I)),
    ("current_company", re.compile(r"current (company|employer)", re.I)),
]
# Name-like questions that are not the name itself.
NOT_NAME = re.compile(r"pronunciation|pronounce|nickname|\brefer|recruiter|manager", re.I)


# ---------------------------------------------------------------- url handling

HOSTS = {
    "greenhouse": {"boards.greenhouse.io", "job-boards.greenhouse.io", "boards.eu.greenhouse.io",
                   "job-boards.eu.greenhouse.io"},
    "lever": {"jobs.lever.co", "jobs.eu.lever.co"},
    "ashby": {"jobs.ashbyhq.com"},
}


def _host(url):
    return (urllib.parse.urlparse(url or "").hostname or "").rstrip(".").lower()


def detect(url):
    """Which ATS hosts this apply link: https and an exact ATS host only, never a lookalike.

    Company careers pages that embed Greenhouse (?gh_jid=) are not detected: the board token
    cannot be derived from them, and their host is not Greenhouse.
    """
    if not url:
        return None
    u = urllib.parse.urlparse(url.strip())
    if u.scheme != "https":
        return None
    host = _host(url.strip())
    parts = [p for p in u.path.split("/") if p]
    query = urllib.parse.parse_qs(u.query)
    if host in HOSTS["greenhouse"]:
        if len(parts) >= 3 and parts[1] == "jobs" and parts[2].isdigit():
            return "greenhouse"  # /<board>/jobs/<id>
        if parts[:2] == ["embed", "job_app"] and query.get("token", [""])[0].isdigit():
            return "greenhouse"
        return None
    if host in HOSTS["lever"] and len(parts) >= 2:
        return "lever"
    if host in HOSTS["ashby"] and len(parts) >= 2:
        return "ashby"
    return None


def form_url(url):
    """The page that carries the application form itself (same allowed host)."""
    kind = detect(url)
    u = urllib.parse.urlparse(url.strip())
    host = _host(url.strip())
    parts = [p for p in u.path.split("/") if p]
    if kind == "lever":
        return f"https://{host}/{parts[0]}/{parts[1]}/apply"
    if kind == "ashby":
        return f"https://{host}/{parts[0]}/{parts[1]}/application"
    return url


def on_allowed_host(page_url, kind):
    return _host(page_url) in HOSTS.get(kind, set())


# ---------------------------------------------------------------- text helpers

def clean(text):
    text = re.sub(r"\s+", " ", (text or "")).strip()
    return re.sub(r"\s*[*✱]\s*$", "", text).strip()


def norm(text):
    return re.sub(r"[^a-z0-9а-яё]+", " ", (text or "").lower()).strip()


def best_option(answer, options):
    """Index of the option that matches the answer best, or None."""
    a = norm(answer)
    if not a or not options:
        return None
    normed = [norm(o) for o in options]
    for i, o in enumerate(normed):
        if o == a:
            return i
    for i, o in enumerate(normed):  # "Yes" answers "Yes, I am authorized"
        if o and (o.startswith(a + " ") or a.startswith(o + " ")):
            return i
    for i, o in enumerate(normed):
        if o and (a in o or o in a):
            return i
    scores = [difflib.SequenceMatcher(None, a, o).ratio() for o in normed]
    i = max(range(len(scores)), key=scores.__getitem__)
    return i if scores[i] >= 0.6 else None


def classify(question):
    """'standard:<key>', 'eeo', 'consent' or 'ask' for one discovered question."""
    label, qtype = question["label"], question["type"]
    if EEO.search(label) and qtype in ("select", "radio", "checkbox", "combobox"):
        return "eeo"
    if qtype == "checkbox" and question["required"] and (CONSENT.search(label) or len(question["options"]) <= 1):
        return "consent"
    if qtype in ("radio", "checkbox"):
        return "ask"  # a choice group is never a standard text field ("Location" checkboxes broke a Greenhouse form)
    for key, pattern in STANDARD:
        if not pattern.search(label):
            continue
        if key in ("resume", "cover_letter") and qtype not in ("file", "textarea", "text"):
            continue
        if key == "resume" and qtype != "file":
            continue
        if key in ("first_name", "last_name", "full_name") and NOT_NAME.search(label):
            continue
        if key in ("first_name", "last_name", "full_name", "email", "phone", "linkedin", "github", "website",
                   "current_company") and qtype not in ("text", "textarea"):
            continue
        return f"standard:{key}"
    if qtype == "file" and not question["required"]:
        return "skip"  # Ashby "autofill from resume" and other optional uploads
    return "ask"


def standard_value(key, applicant, letter):
    a = applicant
    full = a.get("full_name") or " ".join(x for x in (a.get("first_name"), a.get("last_name")) if x)
    return {
        "first_name": a.get("first_name"), "last_name": a.get("last_name"), "full_name": full,
        "email": a.get("email"), "phone": a.get("phone"), "phone_country": a.get("country"),
        "location": a.get("location"), "linkedin": a.get("linkedin"), "github": a.get("github"),
        "website": a.get("website"), "current_company": a.get("current_company"), "cover_letter": letter,
    }.get(key)


MAX_OPTIONS = 60  # long lists (universities, countries) are cut for the model; matching uses the full list
FALLBACK = re.compile(r"\bother\b|not listed|none|n/a|prefer not", re.I)


def public_question(q):
    """The question as answer_fn sees it (contract shape, long option lists shortened)."""
    options = q["options"]
    out = {"id": q["id"], "label": q["label"], "type": "select" if q["type"] == "combobox" else q["type"],
           "options": options, "required": bool(q["required"])}
    if len(options) > MAX_OPTIONS:
        keep = options[:MAX_OPTIONS] + [o for o in options[MAX_OPTIONS:] if FALLBACK.search(o)]
        out["options"] = keep
        out["options_total"] = len(options)  # answer with the exact text; options beyond the cut still match
    return out


# ---------------------------------------------------------------- discovery (runs in the page)

DISCOVER_JS = r"""
([contSel, titleSel]) => {
  const vis = e => { if (e.type === 'file') return true; const r = e.getBoundingClientRect();
    const s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const txt = e => (e ? (e.innerText || e.textContent || '') : '').replace(/\s+/g, ' ').trim();
  const labelFor = e => {
    const ids = (e.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
    for (const id of ids) { const l = document.getElementById(id); if (l && txt(l)) return txt(l); }
    if (e.id) { const l = document.querySelector('label[for="' + CSS.escape(e.id) + '"]'); if (l && txt(l)) return txt(l); }
    return '';
  };
  const titleOf = c => {
    if (!c) return '';
    for (const t of c.querySelectorAll(titleSel)) {
      if (t.querySelector('input[type=radio],input[type=checkbox]')) continue;
      const v = txt(t); if (v) return v;
    }
    return '';
  };
  const reqOf = (e, c, title) => !!(e.required || e.getAttribute('aria-required') === 'true' ||
      /[*✱]\s*$/.test(title) || (c && (c.querySelector('[class*=required i]') ||
      (c.getAttribute('aria-required') === 'true'))));
  let n = 0; const out = []; const groups = new Map();
  const controls = document.querySelectorAll('input, textarea, select, button[data-option]');
  for (const e of controls) {
    const type = (e.tagName === 'BUTTON') ? 'yesno' : (e.tagName === 'SELECT') ? 'select' :
                 (e.tagName === 'TEXTAREA') ? 'textarea' : (e.type || 'text').toLowerCase();
    if (['hidden', 'submit', 'button', 'search', 'image', 'reset'].includes(type)) continue;
    if (e.name === 'g-recaptcha-response' || e.name === 'h-captcha-response' || /recaptcha|captcha/i.test(e.id)) continue;
    if (e.closest('.iti__dropdown-content, .iti__country-list')) continue;
    if (/requiredInput/i.test(e.className || '') || (e.tabIndex === -1 && !e.id && !e.name && e.tagName === 'INPUT' && type === 'text')) continue;
    if (!vis(e) && !['radio', 'checkbox', 'yesno'].includes(type)) continue;
    const c = e.closest(contSel);
    if (type === 'checkbox' && c && c.querySelector('button[data-option]')) continue;  // Ashby yes/no backing box
    if (['radio', 'checkbox', 'yesno'].includes(type)) {
      const key = c || e.closest('ul, fieldset') || e.parentElement;
      let g = groups.get(key);
      if (!g) {
        const title = titleOf(key) || (key.querySelector('legend') ? txt(key.querySelector('legend')) : '');
        g = {id: 'q' + (n++), label: title, type: type === 'yesno' ? 'radio' : type, options: [], required: false, kind: type};
        key.setAttribute('data-ats-q', g.id); groups.set(key, g); out.push(g);
      }
      const optLabel = type === 'yesno' ? txt(e) : (labelFor(e) || txt(e.closest('label')) || e.value || '');
      e.setAttribute('data-ats-opt', g.id + '-' + g.options.length);
      g.options.push(optLabel);
      if (e.required || e.getAttribute('aria-required') === 'true' || /[*✱]\s*$/.test(g.label)) g.required = true;
      if (!g.required && reqOf(e, c, g.label) && c) g.required = true;
      continue;
    }
    const isCombo = e.getAttribute('role') === 'combobox' || e.classList.contains('select__input');
    let label = labelFor(e) || titleOf(c) || txt(e.closest('label')) || e.getAttribute('aria-label') || e.placeholder || e.name || '';
    if (type === 'file' && /^(attach|upload|upload file)$/i.test(label)) label = titleOf(c) || label;
    const id = 'q' + (n++); e.setAttribute('data-ats-q', id);
    const q = {id, label, type: isCombo ? 'combobox' : (type === 'select' ? 'select' :
               type === 'textarea' ? 'textarea' : type === 'file' ? 'file' : 'text'),
               options: [], required: reqOf(e, c, label), name: e.name || e.id || ''};
    if (e.tagName === 'SELECT') q.options = [...e.options].filter(o => o.value !== '').map(o => txt(o));
    out.push(q);
  }
  return out;
}
"""

AI_BAN = re.compile(
    r"(writing|answers?|responses?|content|text)\s+(?:\w+\s+){0,6}?(?:from|by|with|using)\s+(?:an?\s+)?"
    r"(?:AI|LLMs?|ChatGPT|generative AI|artificial intelligence)\b[^.]{0,120}"
    r"(?:disqualif|reject|not be considered|prohibited|not allowed)"
    r"|(?:do not|don't|please don't|must not)\s+use\s+(?:AI|ChatGPT|LLMs?|generative AI)"
    r"|(?:AI|ChatGPT)[- ]generated\s+(?:answers|responses|applications|content)[^.]{0,80}"
    r"(?:disqualif|reject|not be considered|prohibited|not allowed)", re.I)

CAPTCHA_JS = r"""
() => {
  for (const f of document.querySelectorAll('iframe')) {
    const src = f.src || '';
    if (!/recaptcha|hcaptcha|challenges\.cloudflare\.com|turnstile|arkoselabs|funcaptcha/i.test(src)) continue;
    if (/size=invisible/.test(src) || f.closest('.grecaptcha-badge')) continue;
    const r = f.getBoundingClientRect(); const s = getComputedStyle(f);
    let hidden = s.visibility === 'hidden' || s.display === 'none' || r.width < 60 || r.height < 40;
    for (let p = f.parentElement; p && !hidden; p = p.parentElement) {
      const ps = getComputedStyle(p); if (ps.visibility === 'hidden' || ps.display === 'none' || ps.opacity === '0') hidden = true;
    }
    if (/recaptcha\/(enterprise\/)?anchor/.test(src) && r.height < 70) continue;  // the invisible badge
    if (!hidden) return src.slice(0, 80);
  }
  return '';
}
"""


# ---------------------------------------------------------------- filling

def _letter_file(letter):
    folder = f"{SHOTS}/letters/{int(time.time() * 1000)}"
    os.makedirs(folder, exist_ok=True)
    path = f"{folder}/Cover-Letter.txt"
    with open(path, "w") as f:
        f.write(letter or "")
    return path


def _fill_text(page, q, value):
    loc = page.locator(f"[data-ats-q='{q['id']}']")
    try:
        loc.fill(str(value))
    except Exception:
        # numeric inputs (desired salary, years) reject "EUR 6,500 gross per month": keep the number only
        m = re.search(r"\d[\d,. ]*", str(value))
        if not m:
            raise
        loc.fill(re.sub(r"[^\d.]", "", m.group(0).replace(",", "")).rstrip("."))
    return True


def _visible_options(page):
    return page.locator("[role=option]:visible, .select__option:visible, .dropdown-location:visible, "
                        ".dropdown-results li:visible")


def _fill_combo(page, q, value, pick_first=False):
    loc = page.locator(f"[data-ats-q='{q['id']}']")
    loc.click()
    page.wait_for_timeout(300)
    opts = _visible_options(page)
    texts = [clean(t) for t in opts.all_inner_texts()] if opts.count() else []
    i = best_option(value, texts)
    if i is None:  # long lists filter as you type
        loc.fill(str(value)[:40])
        page.wait_for_timeout(1500)
        opts = _visible_options(page)
        texts = [clean(t) for t in opts.all_inner_texts()] if opts.count() else []
        i = best_option(value, texts)
        if i is None and pick_first and texts:
            i = 0
    if i is None:
        page.keyboard.press("Escape")
        return False
    opts.nth(i).click()
    page.wait_for_timeout(300)
    return True


def _options_of_combo(page, q):
    """Open a react-select once to read its options (Greenhouse renders them only when open)."""
    loc = page.locator(f"[data-ats-q='{q['id']}']")
    try:
        loc.click(timeout=3000)
        page.wait_for_timeout(400)
        opts = _visible_options(page)
        texts = [clean(t) for t in opts.all_inner_texts()][:200] if opts.count() else []
        if not texts:
            # Ashby autocompletes show nothing until something is typed; a common letter lists almost everything
            for probe in ("e", "a", "o"):
                loc.fill(probe)
                page.wait_for_timeout(1000)
                opts = _visible_options(page)
                found = [clean(t) for t in opts.all_inner_texts() if "\n" not in t] if opts.count() else []
                texts += [t for t in found if t and t not in texts]
            loc.fill("")
        page.keyboard.press("Escape")
        return texts[:200]
    except Exception:
        return []


def _choose(page, q, answer, multi=False):
    """Pick option(s) of a radio/checkbox/yes-no group by answer text."""
    wanted = [str(answer)]
    if multi:
        wanted = [a for a in re.split(r"\s*[;\n]\s*", str(answer)) if a]
        if len(wanted) == 1 and best_option(wanted[0], q["options"]) is None:
            wanted = [a for a in re.split(r"\s*,\s*", wanted[0]) if a]  # "English, Russian"
    done = 0
    for want in wanted:
        i = best_option(want, q["options"])
        if i is None:
            continue
        opt = page.locator(f"[data-ats-opt='{q['id']}-{i}']")
        if q.get("kind") == "yesno":
            opt.click()
        else:
            try:
                opt.check(force=True, timeout=3000)
            except Exception:
                el_id = opt.get_attribute("id")
                lab = page.locator(f"label[for='{el_id}']") if el_id else None
                if lab is not None and lab.count():
                    lab.first.click()
                else:
                    opt.click(force=True)
        done += 1
    return done > 0


def _select_native(page, q, answer):
    if not q["options"]:  # options that arrived after discovery (Ashby loads some lists late)
        loc = page.locator(f"[data-ats-q='{q['id']}'] option")
        q["options"] = [clean(t) for t in loc.all_inner_texts() if clean(t)] if loc.count() else []
    i = best_option(answer, q["options"])
    if i is None:
        i = next((k for k, o in enumerate(q["options"]) if FALLBACK.search(o)), None)  # "Other"
    if i is None:
        return False
    page.locator(f"[data-ats-q='{q['id']}']").select_option(label=q["options"][i])
    return True


def _fill(page, q, value):
    """Put value into question q; True when something was set."""
    if value is None or str(value).strip() == "":
        return False
    t = q["type"]
    if t in ("text", "textarea"):
        return _fill_text(page, q, value)
    if t == "select":
        return _select_native(page, q, value)
    if t == "combobox":
        return _fill_combo(page, q, value)
    if t == "radio":
        return _choose(page, q, value)
    if t == "checkbox":
        return _choose(page, q, value, multi=True)
    return False


def _greenhouse_letter(page, letter):
    """Greenhouse: 'Enter manually' opens a textarea for the cover letter; else attach a .txt."""
    btn = page.locator("button[data-testid='cover_letter-text']")
    if btn.count():
        btn.first.click()
        page.wait_for_timeout(400)
        area = page.locator("#cover_letter_text, textarea[name='cover_letter_text']")
        if area.count():
            area.first.fill(letter)
            return True
    inp = page.locator("input#cover_letter[type=file]")
    if inp.count():
        inp.first.set_input_files(_letter_file(letter))
        return True
    return False


def _screenshot(page, host):
    os.makedirs(SHOTS, exist_ok=True)
    path = f"{SHOTS}/{host}-{time.strftime('%Y%m%d-%H%M%S')}.png"
    try:
        page.screenshot(path=path, full_page=True)
    except Exception:
        return None
    return path


def _login_wall(page, kind):
    if page.locator("input[type=password]:visible").count():
        return True
    return bool(re.search(r"login|signin|sign-in|/auth", page.url, re.I))


def _confirmed(page):
    if CONFIRM_URL.search(page.url):
        return True
    try:
        body = page.inner_text("body", timeout=3000)
    except Exception:
        return False
    return bool(CONFIRM_TEXT.search(body))


def _visible_errors(page):
    sel = ("[class*=error i]:visible, [role=alert]:visible, .ashby-application-form-errors:visible, "
           ".error-message:visible")
    try:
        texts = [clean(t) for t in page.locator(sel).all_inner_texts()]
    except Exception:
        return ""
    return "; ".join(t for t in texts if t and ERROR_TEXT.search(t))[:300]


# ---------------------------------------------------------------- main entry

CODE_JS = r"""
() => {
  if (!/verification code was sent|security code|enter the .{0,20}code/i.test(document.body.innerText)) return 0;
  const boxes = [...document.querySelectorAll('input')].filter(i => i.maxLength === 1 && i.getBoundingClientRect().width > 0);
  if (boxes.length >= 4) return boxes.length;
  return document.querySelector('input[id*=security i], input[name*=security i], input[autocomplete=one-time-code]') ? 1 : 0;
}
"""


def _enter_code(page, code):
    boxes = page.locator("input[maxlength='1']")
    if boxes.count() >= len(code):
        for i, ch in enumerate(code):
            boxes.nth(i).fill(ch)
    else:
        page.locator("input[id*=security i], input[name*=security i], input[autocomplete=one-time-code]").first.fill(code)


def apply(url, applicant, cv_path, letter, answer_fn, dry=False, code_fn=None, letter_pdf=None):
    """code_fn(since_ts) -> str | None: the e-mail verification code some ATS (Greenhouse) ask for after submit."""
    kind = detect(url)
    if not kind:
        return {"status": "needs_manual", "reason": "unknown ATS", "screenshot": None, "answers": {}}
    from playwright.sync_api import sync_playwright  # heavy, so only when a form is opened

    cfg = ATS[kind]
    host = kind
    shot, answers = None, {}

    def result(status, reason):
        return {"status": status, "reason": reason, "screenshot": shot, "answers": answers}

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--disable-dev-shm-usage", "--disable-gpu"])
        try:
            ctx = browser.new_context(user_agent=UA, locale="en-US", viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            page.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "font", "media")
                       else r.continue_())
            page.goto(form_url(url), wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
            if not on_allowed_host(page.url, kind):
                return result("needs_manual", f"redirected off {kind}: {_host(page.url)}")
            try:
                page.wait_for_selector("input[type=email], input[type=text], textarea", timeout=20_000)
            except Exception:
                shot = _screenshot(page, host)
                return result("needs_manual", "no application form on the page (closed vacancy or login)")
            page.wait_for_timeout(1500)
            if not on_allowed_host(page.url, kind):
                return result("needs_manual", f"redirected off {kind}: {_host(page.url)}")
            if _login_wall(page, kind):
                shot = _screenshot(page, host)
                return result("needs_manual", "login required")
            # 2026-10-20: some employers forbid AI-written answers (DatologyAI: "permanent disqualification").
            # Such a form is left to the person, in their own words.
            if AI_BAN.search(page.inner_text("body", timeout=5000) or ""):
                return result("needs_manual", "форма запрещает ответы, написанные ИИ: заполни своими словами")

            questions = page.evaluate(DISCOVER_JS, [cfg["containers"], cfg["titles"]])
            for q in questions:
                q["label"] = clean(q["label"])
                if not q["label"] and len(q["options"]) == 1:
                    q["label"] = clean(q["options"][0])  # a lone checkbox labelled by its own text

            # 1. resume first: Lever and Ashby parse it and may overwrite text fields we fill later
            problems = []
            for q in questions:
                if classify(q) == "standard:resume":
                    page.locator(f"[data-ats-q='{q['id']}']").set_input_files(cv_path)
                    answers[q["label"] or "resume"] = os.path.basename(cv_path)
            page.wait_for_timeout(4000)

            # 2. standard fields, EEO, consents; collect the rest for answer_fn
            to_ask, letter_done = [], False
            for q in questions:
                cls = classify(q)
                if cls in ("standard:resume", "skip"):
                    continue
                if cls == "eeo":
                    i = next((k for k, o in enumerate(q["options"]) if DECLINE.search(o)), None)
                    if q["type"] == "combobox":
                        opts = _options_of_combo(page, q)
                        k = next((k for k, o in enumerate(opts) if DECLINE.search(o)), None)
                        ok = k is not None and _fill_combo(page, q, opts[k])
                    elif i is not None:
                        ok = _fill(page, q, q["options"][i])
                    else:
                        ok = False
                    if ok:
                        answers[q["label"]] = "decline"
                    elif q["required"]:
                        problems.append(f"required demographic question without a decline option: {q['label'][:60]}")
                    continue
                if cls == "consent":
                    if _choose(page, q, q["options"][0] if q["options"] else "yes", multi=True):
                        answers[q["label"][:80]] = "checked"
                    continue
                if cls.startswith("standard:"):
                    key = cls.split(":", 1)[1]
                    value = standard_value(key, applicant, letter)
                    if key == "cover_letter":
                        if kind == "greenhouse" and q["type"] == "file":
                            letter_done = _greenhouse_letter(page, letter)
                        elif q["type"] == "file":
                            page.locator(f"[data-ats-q='{q['id']}']").set_input_files(
                                letter_pdf if letter_pdf and os.path.exists(letter_pdf) else _letter_file(letter))
                            letter_done = True
                        elif q["type"] in ("text", "textarea") and letter:
                            letter_done = _fill_text(page, q, letter)
                        answers[q["label"] or "cover letter"] = "letter"
                        continue
                    if key == "location" and q["type"] == "combobox":
                        short = _options_of_combo(page, q)
                        if 0 < len(short) <= 15 and best_option(applicant.get("city") or "", short) is None \
                                and best_option(applicant.get("country") or "", short) is None:
                            q["options"] = short  # regions like "Europe / Asia / Other": the model chooses
                            to_ask.append(q)
                            continue
                    if key == "location" and q["type"] == "select" and len(q["options"]) <= 15 \
                            and best_option(applicant.get("country") or "", q["options"]) is None:
                        to_ask.append(q)
                        continue
                    if key == "location" and q["type"] in ("combobox", "select"):
                        # a list of places: try the city, then the country, then the full string
                        ok = False
                        for v in (applicant.get("city"), applicant.get("country"), value):
                            if v and (_fill_combo(page, q, v) if q["type"] == "combobox" else _select_native(page, q, v)):
                                ok, value = True, v
                                break
                        if not ok and q["type"] == "combobox":
                            ok = _fill_combo(page, q, applicant.get("country") or value, pick_first=True)
                    elif key == "location" or (key == "phone_country" and q["type"] == "combobox"):
                        ok = (_fill_combo(page, q, value, pick_first=True) if q["type"] == "combobox"
                              else _fill_location_text(page, q, value))
                    else:
                        ok = _fill(page, q, value)
                    if ok:
                        answers[q["label"]] = value
                    elif q["required"]:
                        problems.append(f"no value for required field: {q['label'][:60]}")
                    continue
                if q["type"] == "file":
                    if q["required"]:
                        problems.append(f"required upload we cannot provide: {q['label'][:60]}")
                    continue
                if q["type"] == "combobox":
                    q["options"] = _options_of_combo(page, q)
                elif q["type"] == "select" and not q["options"]:
                    # options loaded on demand (Ashby): read them now, else treat the field as a combobox
                    loc = page.locator(f"[data-ats-q='{q['id']}'] option")
                    q["options"] = [clean(t) for t in loc.all_inner_texts() if clean(t)] if loc.count() else []
                    if not q["options"]:
                        # Ashby: a hidden <select> next to the real input[role=combobox]; move the marker to it
                        page.evaluate("""(id) => { const el = document.querySelector(`[data-ats-q='${id}']`);
                            const c = el && el.closest('fieldset, .ashby-application-form-field-entry, .field-wrapper');
                            const cb = c && c.querySelector('input[role=combobox]');
                            if (cb && cb !== el) { el.removeAttribute('data-ats-q'); cb.setAttribute('data-ats-q', id); } }""",
                                      q["id"])
                        q["type"] = "combobox"
                        q["options"] = _options_of_combo(page, q)
                to_ask.append(q)

            if kind == "greenhouse" and letter and not letter_done:
                letter_done = _greenhouse_letter(page, letter)

            # 3. one call for everything else
            if to_ask:
                public = [public_question(q) for q in to_ask]
                try:
                    given = answer_fn(public) or {}
                except Exception as exc:
                    shot = _screenshot(page, host)
                    return result("needs_manual", f"answer_fn failed: {type(exc).__name__}: {exc}"[:200])
                for q in to_ask:
                    value = given.get(q["id"])
                    ok = False
                    try:
                        ok = _fill(page, q, value)
                    except Exception as exc:
                        problems.append(f"could not fill {q['label'][:50]}: {type(exc).__name__}")
                    if ok:
                        answers[q["label"]] = value
                    elif q["required"]:
                        problems.append(f"required question left empty: {q['label'][:60]}")

            captcha = page.evaluate(CAPTCHA_JS)
            if captcha:
                problems.append(f"visible captcha ({captcha})")
            if dry:
                shot = _screenshot(page, host)
                state = "blocked: " + "; ".join(problems) if problems else "ready to submit"
                return result("needs_manual", f"dry run, {state}")
            if problems:
                shot = _screenshot(page, host)
                return result("needs_manual", "; ".join(problems)[:500])

            # 4. submit and wait for the confirmation
            if not on_allowed_host(page.url, kind):
                shot = _screenshot(page, host)
                return result("needs_manual", f"left {kind} before submit: {_host(page.url)}")
            button = page.locator(cfg["submit"]).first
            button.scroll_into_view_if_needed()
            button.click()
            submitted_at, code_used = time.time(), False
            deadline = time.time() + CONFIRM_WAIT
            while time.time() < deadline:
                page.wait_for_timeout(1000)
                if not code_used and page.evaluate(CODE_JS):
                    if not on_allowed_host(page.url, kind):  # never hand a mailed code to another site
                        shot = _screenshot(page, host)
                        return result("needs_manual", f"code asked by {_host(page.url)}, not {kind}")
                    code = code_fn(submitted_at) if code_fn else None
                    if not code:
                        shot = _screenshot(page, host)
                        return result("needs_manual", "e-mail verification code not received")
                    _enter_code(page, code)
                    code_used = True
                    page.wait_for_timeout(500)
                    button.click()
                    deadline = time.time() + CONFIRM_WAIT
                    continue
                if _confirmed(page):
                    shot = _screenshot(page, host)
                    return result("submitted", "confirmation shown")
                captcha = page.evaluate(CAPTCHA_JS)
                if captcha:
                    shot = _screenshot(page, host)
                    return result("needs_manual", f"captcha challenge after submit ({captcha})")
            shot = _screenshot(page, host)
            errors = _visible_errors(page)
            return result("failed", f"no confirmation after submit{': ' + errors if errors else ''}")
        except Exception as exc:
            try:
                shot = shot or _screenshot(page, host)  # noqa: F821 (page may not exist yet)
            except Exception:
                pass
            return result("failed", f"{type(exc).__name__}: {exc}"[:300])
        finally:
            browser.close()


def _fill_location_text(page, q, value):
    """Lever's location input autocompletes; pick the first suggestion if one appears."""
    if not value:
        return False
    loc = page.locator(f"[data-ats-q='{q['id']}']")
    loc.fill("")
    loc.type(str(value).split(",")[0], delay=60)
    page.wait_for_timeout(2000)
    opts = _visible_options(page)
    if opts.count():
        texts = [clean(t) for t in opts.all_inner_texts()]
        i = best_option(value, texts)
        opts.nth(i if i is not None else 0).click()
        page.wait_for_timeout(300)
    return True


if __name__ == "__main__":  # manual dry run: ats.py <url> <cv.pdf>
    import json
    import sys

    def show(questions):
        print(json.dumps(questions, ensure_ascii=False, indent=1))
        return {}

    fake = {"first_name": "Test", "last_name": "Tester", "email": "test@example.com", "phone": "+381600000000",
            "location": "Belgrade, Serbia", "country": "Serbia", "linkedin": "https://www.linkedin.com/in/example",
            "website": "https://example.com"}
    print(json.dumps(apply(sys.argv[1], fake, sys.argv[2], "Test letter.", show, dry=True), ensure_ascii=False, indent=1))
