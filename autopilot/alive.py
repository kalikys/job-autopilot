#!/usr/bin/env python3
"""Is a vacancy still open? Used by the autopilot before it spends work on a vacancy, and by a sweep over
the manual queue so closed postings leave it on their own (2026-11-12: the queue was full of archived ones).

check(url) -> ("open" | "closed" | "unknown", reason)
  Greenhouse, Lever, Ashby, Workable: their public APIs say it exactly.
  hirify.me: the agent API answers 404 for an archived vacancy. Hirify archives sooner than companies close,
    so a hirify verdict only counts when the vacancy has no other link to check.
  Any other page: 404/410, or a "no longer accepting" text on it. A blocked or failing page is "unknown",
    and unknown never closes anything.

CLI:
  python alive.py URL...          check links
  python alive.py sweep [--apply] check the open manual queue; --apply moves closed ones to skipped
"""
import http.client
import ipaddress
import json
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
CLOSED_TEXT = re.compile("|".join([
    r"no longer accepting applications", r"(job|position|posting|vacancy|role) (is|has been) (closed|filled|removed)",
    r"this job (is )?no longer (available|exists|open)", r"job (posting )?(has )?expired", r"this job has expired",
    r"position (has been|is) filled", r"no longer available", r"job not found", r"the job you('re| are) looking for",
    r"вакансия (в архиве|закрыта|не найдена|больше не)", r"вакансия перенесена в архив", r"приём откликов (завершён|закрыт)",
]), re.I)


def _public_ip(url):
    """The one public address this URL may be fetched from, or None. Only http(s) on 80/443; every address
    the name resolves to must be public (the machine usually sits in a home LAN: SSRF guard)."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname or (u.port not in (None, 80, 443)):
        return None
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError:
        return None
    ips = [ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        return None
    return str(ips[0])


class _PinnedHTTPS(http.client.HTTPSConnection):
    """Connects to the address checked above, not to a fresh DNS answer (no rebinding between check and
    connect); TLS still verifies the certificate for the real host name (SNI = host)."""
    def __init__(self, host, ip, **kw):
        super().__init__(host, context=ssl.create_default_context(), **kw)
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, ip, **kw):
        super().__init__(host, **kw)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


def _get(url, accept="text/html,application/json", limit=600_000):
    """(status, final url, body). Redirects are followed by hand, each hop checked and pinned again."""
    for _ in range(6):
        ip = _public_ip(url)
        if not ip:
            raise ValueError(f"not a public URL: {url[:80]}")
        u = urllib.parse.urlparse(url)
        cls = _PinnedHTTPS if u.scheme == "https" else _PinnedHTTP
        conn = cls(u.hostname, ip, port=u.port, timeout=20)
        try:
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            conn.request("GET", path, headers={"User-Agent": UA, "Accept": accept, "Host": u.netloc})
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308) and resp.getheader("Location"):
                url = urllib.parse.urljoin(url, resp.getheader("Location"))
                continue
            body = resp.read(limit).decode("utf-8", "replace")
            if resp.status >= 400:
                raise urllib.error.HTTPError(url, resp.status, resp.reason, resp.headers, None)
            return resp.status, url, body
        finally:
            conn.close()
    raise ValueError("too many redirects")


def _status(url, limit=600_000):
    """(http status, final url, body); network trouble is status 0."""
    try:
        return _get(url, limit=limit)
    except urllib.error.HTTPError as exc:
        return exc.code, url, ""
    except Exception:  # noqa: BLE001  DNS, TLS, timeouts: we simply do not know
        return 0, url, ""


def _api_verdict(api_url, what):
    code, _, body = _status(api_url)
    if code in (404, 410):
        return "closed", f"{what}: вакансии больше нет"
    if code == 200:
        return "open", f"{what}: открыта"
    return "unknown", f"{what}: HTTP {code or 'нет ответа'}"


def _greenhouse(u, parts, query):
    eu = ".eu." in u.netloc
    if parts[:2] == ["embed", "job_app"]:
        board, job = query.get("for", [""])[0], query.get("token", [""])[0]
    elif len(parts) >= 3 and parts[1] == "jobs":
        board, job = parts[0], parts[2]
    else:
        return None
    if not (board and job.isdigit()):
        return None
    host = "boards-api.eu.greenhouse.io" if eu else "boards-api.greenhouse.io"
    return _api_verdict(f"https://{host}/v1/boards/{board}/jobs/{job}", "Greenhouse")


def _lever(u, parts):
    if len(parts) < 2:
        return None
    host = "api.eu.lever.co" if ".eu." in u.netloc else "api.lever.co"
    return _api_verdict(f"https://{host}/v0/postings/{parts[0]}/{parts[1]}", "Lever")


def _ashby(parts):
    if len(parts) < 2:
        return None
    code, _, body = _status(f"https://api.ashbyhq.com/posting-api/job-board/{parts[0]}", limit=50_000_000)
    if code != 200:
        return "unknown", f"Ashby: HTTP {code or 'нет ответа'}"
    try:
        ids = {j.get("id") for j in json.loads(body).get("jobs", [])}
    except ValueError:
        return "unknown", "Ashby: ответ не JSON"
    return ("open", "Ashby: открыта") if parts[1] in ids else ("closed", "Ashby: вакансии нет на доске")


def _workable(parts):
    if len(parts) < 3 or parts[1] != "j":
        return None
    return _api_verdict(f"https://apply.workable.com/api/v3/accounts/{parts[0]}/jobs/{parts[2]}", "Workable")


def _hirify(parts):
    m = re.match(r"(\d+)", parts[1]) if len(parts) >= 2 and parts[0] == "jobs" else None
    if not m:
        return None
    try:
        import hirify_collect  # needs the key on the VM
        hirify_collect.api(f"/vacancies/{m.group(1)}")
        return "open", "hirify: открыта"
    except urllib.error.HTTPError as exc:
        return ("closed", "hirify: вакансия в архиве") if exc.code == 404 else ("unknown", f"hirify: HTTP {exc.code}")
    except Exception as exc:  # noqa: BLE001
        return "unknown", f"hirify: {type(exc).__name__}"


def check(url):
    url = (url or "").strip()
    if not re.match(r"https?://", url):
        return "unknown", "не ссылка"
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    parts = [p for p in u.path.split("/") if p]
    query = urllib.parse.parse_qs(u.query)
    special = None
    if host.endswith("greenhouse.io"):
        special = _greenhouse(u, parts, query)
    elif host.endswith("lever.co"):
        special = _lever(u, parts)
    elif host == "jobs.ashbyhq.com":
        special = _ashby(parts)
    elif host == "apply.workable.com":
        special = _workable(parts)
    elif host.endswith("hirify.me"):
        special = _hirify(parts)
    if special:
        return special
    if host in ("t.me", "lnkd.in") or host.endswith("linkedin.com"):
        return "unknown", "ссылку не проверить"
    if len(parts) == 0:
        return "unknown", "главная страница сайта, не вакансия"
    code, final, body = _status(url)
    if code in (404, 410):
        return "closed", f"страница отдаёт {code}"
    if code != 200:
        return "unknown", f"HTTP {code or 'нет ответа'}"
    text = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", body, flags=re.S | re.I)
    m = CLOSED_TEXT.search(text)
    if m:
        return "closed", f"на странице: «{m.group(0)}»"
    return "open", "страница открывается"


def links_of(rec):
    """Links a ledger record points to: the apply destination first, the vacancy page last."""
    out = []
    for part in str(rec.get("detail") or "").split(" · "):
        part = part.strip()
        if re.match(r"https?://", part):
            out.append(part)
    if rec.get("url") and rec["url"] not in out:
        out.append(rec["url"])
    return out


def verdict(rec):
    """One verdict for a ledger record. Any open link keeps it open; hirify alone decides only when it is
    the only link; an employer link that is gone closes it."""
    links = links_of(rec)
    results = [(link, *check(link)) for link in links]
    if any(state == "open" and "hirify" not in link for link, state, _ in results):
        return "open", "открыта у работодателя"
    own = [(link, s, r) for link, s, r in results if "hirify.me" not in link]
    closed = [(link, r) for link, s, r in own if s == "closed"]
    if closed:
        return "closed", closed[0][1]
    if not own and results and results[0][1] == "closed":
        return "closed", results[0][2]
    if any(s == "open" for _, s, _ in results):
        return "open", "открыта"
    return "unknown", "; ".join(r for _, _, r in results)[:200] or "ссылок нет"


def sweep(apply=False):
    import autoapply
    ledger = autoapply.load_ledger()
    try:  # what was already sent by hand stays as it is
        import dashboard
        done = {v["vid"] for v in dashboard.request("GET", "/api/autopilot/mine")}
    except Exception as exc:  # noqa: BLE001
        print(f"dashboard unavailable ({type(exc).__name__}), stopping: cannot tell sent from unsent")
        return None
    queue = [k for k, r in ledger.items() if r.get("status") == "manual" and k not in done]
    counts = {"open": 0, "closed": 0, "unknown": 0}
    for vid in queue:
        rec = ledger[vid]
        state, reason = verdict(rec)
        counts[state] += 1
        print(f"{state:8} {vid:18} {(rec.get('company') or '?')[:28]:28} {reason}", flush=True)
        if state == "closed" and apply:
            rec.update({"status": "skipped", "closed_from": "manual", "reason": f"Вакансия закрыта: {reason}"[:300],
                        "at": time.strftime("%Y-%m-%d %H:%M")})
            autoapply.save_ledger(ledger)
        time.sleep(0.3)
    print(counts)
    return counts


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "sweep":
        sweep(apply="--apply" in args)
    else:
        for a in args:
            print(*check(a))
