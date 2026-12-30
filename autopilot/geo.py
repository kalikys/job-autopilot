#!/usr/bin/env python3
"""Where a vacancy is, read from its data, and the relocation priority that follows.

A scoring model likes to invent the company country, so the place is checked against the vacancy:
  - it comes only from structured fields (regions, cities, work_format, the hirify search it was found by)
    and, for relocation support, from a literal quote of the vacancy text;
  - every adjustment carries its evidence, which goes into the reason shown on the dashboard card;
  - when the data says nothing, nothing changes.

Rules, applied after the model's score:
  +1 (to at most 5) for a score >= 3 when the job is on-site, hybrid or with relocation in one of the
     [places.priority] places: it moves such vacancies up the queue, never lifts a rejected one.
  -1 (to at least 1) when the job needs a move to a named country that is neither a priority nor home,
     has no remote option, and its text has no relocation or visa support at all.
"""
import re

import places
import settings

# Country names as the dashboard shows them; only what the vacancy data names is mapped.
COUNTRIES = {
    "Кипр": r"\bcyprus\b|limassol|nicosia", "Сербия": r"\bserbia\b|belgrade|novi[ _]sad",
    "Словакия": r"\bslovakia\b|bratislava|ko[sš]ice", "Словения": r"\bslovenia\b|ljubljana",
    "Казахстан": r"kazakhstan|almaty|astana", "Грузия": r"\bgeorgia\b(?!,? (usa|us|united states))|tbilisi",
    "Германия": r"\bgermany\b|berlin|munich|münchen|hamburg|frankfurt|cologne|köln|stuttgart|leipzig",
    "Нидерланды": r"netherlands|amsterdam|rotterdam|utrecht|eindhoven|the hague",
    "Франция": r"\bfrance\b|paris|toulouse|lyon|bordeaux|nantes|lille|grenoble",
    "Испания": r"\bspain\b|madrid|barcelona|valencia|malaga|málaga|seville|san sebasti",
    "Италия": r"\bitaly\b|milan|rome|turin|bologna", "Польша": r"\bpoland\b|warsaw|krak[oó]w|wroc[lł]aw|gda[nń]sk",
    "Великобритания": r"united kingdom|\buk\b|england|london|manchester|edinburgh|cambridge",
    "Ирландия": r"ireland|dublin", "Португалия": r"portugal|lisbon|porto",
    "Швейцария": r"switzerland|zurich|zürich|geneva|lausanne|nyon|basel", "Австрия": r"austria|vienna|wien",
    "Чехия": r"czech|prague|brno", "Эстония": r"estonia|tallinn", "Латвия": r"latvia|riga", "Литва": r"lithuania|vilnius",
    "Финляндия": r"finland|helsinki|espoo", "Швеция": r"sweden|stockholm|gothenburg", "Дания": r"denmark|copenhagen",
    "Норвегия": r"norway|oslo", "Бельгия": r"belgium|brussels|antwerp", "Люксембург": r"luxembourg",
    "Венгрия": r"hungary|budapest", "Румыния": r"romania|bucharest|cluj", "Болгария": r"bulgaria|sofia",
    "Хорватия": r"croatia|zagreb", "Греция": r"greece|athens", "Мальта": r"malta",
    "США": r"united states|\busa?\b|new york|san francisco|seattle|austin|boston|chicago|denver|california|texas",
    "Канада": r"canada|toronto|vancouver|montreal", "ОАЭ": r"emirates|\buae\b|dubai|abu dhabi",
    "Саудовская Аравия": r"saudi|\bksa\b|riyadh", "Израиль": r"israel|tel aviv", "Армения": r"armenia|yerevan",
    "Россия": r"russia|россия|москва|санкт-петербург|казань|новосибирск|екатеринбург",
}
EUROPE_WIDE = r"\beurope\b|\bemea\b|\beu\b|european union|anywhere|worldwide|world|global"
RELOCATION_TEXT = re.compile(
    r"[^.\n]{0,80}(relocation (package|support|assistance|bonus|help)|help(ing)? (you )?(with )?relocat"
    r"|visa sponsorship|sponsor(s|ing)? (a |your |the )?(work )?visa|work permit (support|sponsorship)"
    r"|blue card|we (will |can )?(support|assist) (with )?(your )?(relocation|visa)"
    r"|помо(щь|жем|гаем) с (переездом|релокацией|визой)|релокационн|визов(ая|ую) поддержк|оплачиваем переезд)"
    r"[^.\n]{0,60}", re.I)


def _listify(x):
    if isinstance(x, list):
        return [str(i) for i in x]
    if isinstance(x, str) and x.strip().startswith("["):
        return [s.strip(" '\"") for s in x.strip("[]").split(",") if s.strip(" '\"")]
    return [str(x)] if x else []


def where(vacancy):
    """{"text": location text from fields, "mode": remote|move|mixed|unknown, "countries": [...],
    "target": target name or None, "support": quote or None, "evidence": [..]} — data only."""
    regions = _listify(vacancy.get("regions"))
    if len(regions) > 15:  # himalayas lists every allowed country: that is "worldwide", not a place
        regions = ["worldwide"]
    cities = [c.replace("_", " ") for c in _listify(vacancy.get("cities"))]
    wf = [w.lower() for w in _listify(vacancy.get("work_format"))]
    loc = " ; ".join(regions + cities)
    low = loc.lower()
    evidence = []
    if loc:
        evidence.append(f"место в данных: {loc[:120]}")
    if wf:
        evidence.append(f"формат: {', '.join(wf)}")

    remote = "remote" in wf or bool(re.search(r"\bremote\b|anywhere|worldwide|удал[её]н", low))
    move = bool(set(wf) & {"onsite", "hybrid"}) or bool(re.search(r"hybrid|on-?site|office|relocation", low))
    search = vacancy.get("search")
    if search in (settings.section("hirify").get("relocation_searches") or []) and not remote:
        move = True
        evidence.append(f"найдена поиском hirify «{search}»")
    mode = "mixed" if remote and move else "remote" if remote else "move" if move else "unknown"

    countries = [name for name, pat in COUNTRIES.items() if re.search(pat, low)]
    target = next((name for name, pat in (settings.section("places").get("priority") or {}).items() if re.search(pat, low)), None)

    m = RELOCATION_TEXT.search(str(vacancy.get("description") or ""))
    support = m.group(0).strip() if m else None
    if not support and search == "sponsor":
        support = "hirify отметил визовое спонсорство (поиск «sponsor»)"
    if support:
        evidence.append(f"в тексте: «{support[:140]}»")
    return {"text": loc, "mode": mode, "countries": countries, "target": target, "support": support,
            "evidence": evidence, "home": bool(places.home().search(low))}


def adjust(score, vacancy):
    """(new score, note or None, country from data or None)."""
    w = where(vacancy)
    country = w["countries"][0] if len(w["countries"]) == 1 else None
    if score is None:
        return score, None, country
    if w["target"] and w["mode"] in ("move", "mixed") and score >= 3:
        new = min(5, score + 1)
        return new, f"приоритет: {w['target']} ({'; '.join(w['evidence'])})"[:300], country
    named_elsewhere = w["countries"] and not w["target"] and not w["home"] and not re.search(EUROPE_WIDE, w["text"].lower())
    if w["mode"] == "move" and named_elsewhere and not w["support"]:
        new = max(1, score - 1)
        if new != score:
            return new, (f"−1: переезд в {', '.join(w['countries'][:3])} без поддержки переезда в тексте "
                         f"({'; '.join(w['evidence'])})")[:300], country
    return score, None, country


def retag(apply=False):
    """One pass over the open queue (manual + queued) with the same rules; idempotent."""
    import json
    import time
    import autoapply
    ledger = autoapply.load_ledger()
    for vid, r in ledger.items():
        if r.get("status") not in ("manual", "queued") or "приоритет:" in (r.get("reason") or "") \
                or "−1:" in (r.get("reason") or ""):
            continue
        path = settings.state(f"vacancies/{vid}.json")
        try:
            old = int(r.get("score"))
            with open(path) as f:
                vacancy = json.load(f)
        except (TypeError, ValueError, OSError):
            continue
        new, note, _ = adjust(old, vacancy)
        if not note:
            continue
        print(f"{r['status']:7} {old}->{new} {(r.get('company') or '?')[:28]:28} {note[:150]}")
        if apply:
            r.setdefault("model_score", old)
            r.update({"score": new, "reason": f"{r.get('reason') or ''} · {note}"[:500]})
            if new < autoapply.limit("threshold", 3):
                r.update({"status": "skipped", "geo_from": r["status"], "at": time.strftime("%Y-%m-%d %H:%M")})
    if apply:
        autoapply.save_ledger(ledger)


if __name__ == "__main__":
    import json
    import sys
    if sys.argv[1:2] == ["retag"]:
        retag(apply="--apply" in sys.argv)
        sys.exit()
    for path in sys.argv[1:]:
        v = json.load(open(path))
        print(path, json.dumps(where(v), ensure_ascii=False))
