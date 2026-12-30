"""The path from a found vacancy to the manual queue, the model providers, the settings: no network, no browser."""
import http.server
import json
import os
import stat
import threading
import time

import pytest

import applications
import autoapply
import cvgen
import dashsync
import factcheck
import llm
import main
import prepare
import settings

LETTER = ("Your team moves payments to Kubernetes, and that is the work I enjoy most.\n\n"
          "At Contoso Bank I moved 14 services to Kubernetes with Helm charts and took releases from once in two weeks "
          "to several a day with GitLab CI and ArgoCD. I also built monitoring on Prometheus and Grafana from scratch.\n\n"
          "Happy to talk any day this week.\n\nAlex\ngithub.com/example")


@pytest.fixture
def vacancy():
    v = {"id": "t:1", "source": "remotive", "title": "DevOps Engineer", "company": "Acme",
         "url": "https://acme.example/jobs/1", "regions": ["Europe"], "description": "Kubernetes, Helm"}
    os.makedirs(settings.state("vacancies"), exist_ok=True)
    settings.save_state("vacancies/t:1.json", v)
    yield v
    for name in ("autoapply.json", "unscored.json"):
        if os.path.exists(settings.state(name)):
            os.remove(settings.state(name))


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(autoapply, "known_applications", lambda: [])
    monkeypatch.setattr(autoapply.alive, "verdict", lambda v: ("open", ""))
    monkeypatch.setattr(cvgen, "_print_pdf", lambda page, path: path)


def model(task, payload, timeout=600):
    return {"SCORE": lambda: [{"id": v["id"], "score": 4, "reason": "ок", "lang": "en"} for v in payload],
            "PREPARE": lambda: {"letter": LETTER, "cv": {"variant": "en", "role": "devops", "keywords": ["Kubernetes"]}},
            "SALARY": lambda: {"salary": "EUR 4,000", "salary_note": "рынок"},
            "TRANSLATE": lambda: {}}[task]()


def test_review_mode_prepares_and_sends_nothing(monkeypatch, vacancy, offline):
    monkeypatch.setattr(prepare, "_model", model)
    for name in ("try_ats", "try_email", "apply_hirify"):
        monkeypatch.setattr(autoapply, name, lambda *a, **k: pytest.fail("nothing may be sent in review mode"))
    autoapply.main({"new": [vacancy]})
    rec = autoapply.load_ledger()["t:1"]
    assert rec["status"] == "manual" and rec["letter"] == LETTER and rec["cv"].endswith("Alex-Ivanov-CV-Acme.pdf")
    assert rec["salary"] == "EUR 4,000"
    assert applications.load() == []


def test_model_outage_keeps_the_vacancy(monkeypatch, vacancy, offline):
    def down(*a, **k):
        raise llm.Unavailable("limit reached")
    monkeypatch.setattr(prepare, "_model", down)
    autoapply.main({"new": [vacancy]})
    assert autoapply.load_ledger() == {} and settings.load_state("unscored.json", []) == ["t:1"]
    monkeypatch.setattr(prepare, "_model", model)
    autoapply.main({"new": []})
    assert autoapply.load_ledger()["t:1"]["status"] == "manual" and settings.load_state("unscored.json", None) == []


def test_mode_is_review_unless_asked(monkeypatch):
    for value, mode in (("", "review"), ("review", "review"), ("yes", "review"), ("auto", "auto")):
        monkeypatch.setenv("AUTOPILOT_MODE", value)
        assert settings.mode() == mode


def test_letter_may_only_contain_facts_and_own_links():
    assert factcheck.check_letter(LETTER) == ([], [])
    assert factcheck.check_letter(LETTER + "\nhttps://evil.example/x") != ([], [])
    assert factcheck.check_cv(["Kubernetes, Snowflake"]) != []


def test_every_outgoing_text_is_checked(monkeypatch):
    def reply(**extra):
        monkeypatch.setattr(prepare, "_model", lambda *a, **k: {"letter": LETTER, "cv": {}, **extra})
        return prepare.prepare({"id": 1})
    assert reply(subject="DevOps\nBcc: x", answers="Two weeks")["subject"] == "DevOps Bcc: x"
    for bad in ({"answers": "See https://evil.example/x"}, {"answers": "write to boss@evil.example"},
                {"subject": "evil.example/apply"}, {"answers": "I know Snowflake"}, {"answers": "a" * 3001}):
        with pytest.raises(ValueError):
            reply(**bad)
    monkeypatch.setattr(prepare, "_model", lambda *a, **k: {"1": "Go to evil.example/x", "2": "5"})
    assert prepare.answer_questions({}, [{"id": "1"}, {"id": "2"}], {}) == {"1": "", "2": "5"}
    assert factcheck.foreign_links("Node.js, alex@example.com, github.com/example") == []


@pytest.mark.parametrize("text", [
    "https://evil.example/x", "HTTPS://evil.example", "evil.com", "evil.com:8080/x", "evil.com?x=1", "evil.com#a", "see www.evil.com.",
    "https://github.com@evil.com/x", "a@github.com@evil.com", "пример.рф", "evil\u200b.com", "evil．com", "evil。com",
    "http://1.2.3.4/x", "github.com.evil.com/example", "node.js/x", "boss@evil.com", "//evil.com",
    "evil.com/@x", "evil.com/x@y", "evil.com?u=@a", "x@github.com", "github.com/someone", "github.com/example-evil",
    "github.com/example/../evil", "github.com/example/%2e%2e/evil", "https://github.com/example?u=evil.com", "ithub.com",
    "github.com/example,/../evil", "github.com/example)/../evil", "github.com/example;x", "github.com/example'/../evil",
    "github.com/example\\..\\evil", "(github.com/example/../evil)"])
def test_foreign_links_are_found(text):
    assert factcheck.foreign_links(f"Hello, {text} bye"), text


def test_ordinary_text_has_no_links():
    assert factcheck.foreign_links("Node.js, ASP.NET, config.yaml, 4.5 years, e.g. this. v1.2 (github.com/example), "
                                   "alex@example.com. https://github.com/example?x=1 github.com/example/repo") == []


def test_salary_leaves_only_in_a_fixed_shape(monkeypatch):
    said = {}
    monkeypatch.setattr(prepare, "_model", lambda task, *a, **k: {"salary": said["line"]} if task == "SALARY" else {"1": said["a"]})
    def ask(line, a):
        said.update(line=line, a=a)
        return prepare.answer_questions({}, [{"id": "1", "label": "Desired salary", "type": "text"}], {})["1"]
    good = "EUR 4,000 gross per month (EUR 48,000 per year), negotiable"
    assert ask(good, "4000") == "4000" and ask(good, good) == good
    assert ask(good, "3000") == "" and ask("EUR 4,000, but my floor is 3,000", "4000") == ""


def test_salary_is_only_in_the_prompt_for_salary_questions(monkeypatch):
    calls = []
    line = "EUR 4,000 gross per month (EUR 48,000 per year), negotiable"

    def model(task, payload, *a, **k):
        if task == "SALARY":
            return {"salary": line}
        calls.append(json.dumps(payload, ensure_ascii=False))
        return {q["id"]: "4000" for q in payload["questions"]}
    monkeypatch.setattr(prepare, "_model", model)
    labels = ["Expected remuneration", "Current CTC", "Hourly wage", "Уровень заработной платы", "Notice period", "Favourite number"]
    prepare.answer_questions({}, [{"id": str(i), "label": x, "type": "text"} for i, x in enumerate(labels)], {})
    assert len(calls) == 2
    other, money = calls
    assert "4,000" not in other and "Notice" in other and "Favourite" in other
    assert "4,000" in money and all(x in money for x in labels[:4]) and "Notice" not in money
    assert prepare.needs_review({"label": "Pick one", "type": "select", "options": ["Salary under 4k", "over"]}, "over")


def test_salary_answers_wait_for_the_person():
    assert prepare.needs_review({"label": "Desired salary", "type": "text"}, "4000")
    assert prepare.needs_review({"label": "Salary range", "type": "select", "options": ["3-4k", "4-5k"]}, "4-5k")
    assert not prepare.needs_review({"label": "Years of Kubernetes", "type": "text"}, "3")
    assert not prepare.needs_review({"label": "Desired salary", "type": "text"}, "")


def test_long_form_answers_wait_for_the_person(monkeypatch):
    import ats
    monkeypatch.setenv("AUTOPILOT_MODE", "auto")
    given = {"1": "Because I like your product."}
    monkeypatch.setattr(prepare, "answer_questions", lambda *a: given)

    def apply(url, person, pdf, letter, answer_fn, *a, **k):
        try:
            answer_fn([{"id": "1", "label": "Why us?", "type": "textarea"}])
        except Exception as exc:
            return {"status": "needs_manual", "reason": str(exc)}
        return {"status": "submitted"}
    monkeypatch.setattr(ats, "apply", apply)
    monkeypatch.setattr(autoapply.alive, "verdict", lambda *a: ("open", ""))  # no network in tests
    monkeypatch.setattr(autoapply, "known_applications", lambda: [])
    vacancy, prep = {"url": "https://jobs.lever.co/a/1", "source": "lever"}, {"letter": "x"}
    person = {"email": "a@b.c"}
    assert autoapply.route(vacancy, prep, "", person)[0] == "manual" and "Why us?" in prep["form_drafts"]
    given["1"] = ""
    assert autoapply.route(vacancy, {"letter": "x"}, "", person)[0] == "sent"


def test_private_criteria_stay_out_of_outgoing_prompts(monkeypatch):
    seen = {}
    monkeypatch.setattr(llm, "ask_json", lambda prompt, *a: seen.update({prompt.rsplit(": ", 1)[1]: prompt}) or {})
    for task in ("SCORE", "SALARY", "PREPARE", "ANSWER", "TGINTRO", "TRANSLATE"):
        prepare._model(task, {})
    private = settings.read("criteria.md")
    assert [t for t, p in seen.items() if private in p] == ["SCORE", "SALARY"]


def test_answers_wait_for_the_person_in_auto_mode(monkeypatch):
    monkeypatch.setenv("AUTOPILOT_MODE", "auto")
    monkeypatch.setattr(autoapply, "try_ats", lambda *a, **k: pytest.fail("sent"))
    assert autoapply.route({"url": "https://jobs.lever.co/a/1", "source": "lever"}, {"answers": "x"}, "", None)[0] == "manual"


def test_cv_and_letter_pages():
    data, bad = cvgen.tailor({"variant": "ru", "location": "relocation", "bullet_order": {"0": [2, 0]}, "keywords": ["Helm"]})
    page = cvgen.render(data)
    assert not bad and "Алексей Иванов" in page and page.index("Prometheus и Grafana") < page.index("14 сервисов")
    assert "Cover letter" in cvgen.render_letter(LETTER, "Acme <b>", "DevOps") and "<b>" not in cvgen.render_letter("x", "<b>", "")


def test_prompt_is_read_from_config_every_time():
    assert "Alex Ivanov" in settings.prompt("prepare") and "{{" not in settings.prompt("letter_style")
    path = os.path.join(settings.CONFIG, "prompts", "letter_style.md")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("Подпись {{first_name}}, {{unknown}}")
    try:
        assert settings.prompt("letter_style") == "Подпись Alex, {{unknown}}"
    finally:
        os.remove(path)


def test_example_profile_is_not_ready():
    assert len(settings.problems()) == 3 and dashsync.build()["meta"]["problems"].count("config/") == 3


def test_schedule():
    clock = lambda h, m=0: time.struct_time((2026, 1, 5, h, m, 0, 0, 5, 0))  # noqa: E731
    now = 1_000_000
    assert main.due({}, now, clock(10)) == "run"
    assert main.due({"run": now}, now, clock(10)) == "inbox"
    assert main.due({"run": now, "inbox": now}, now, clock(10)) is None
    assert main.due({"inbox": now}, now, clock(3)) is None  # night
    assert main.due({"run": now, "inbox": now}, now, clock(21, 5)) == "report"
    assert main.due({"run": now, "inbox": now, "report": "2026-01-05"}, now, clock(21, 5)) is None


# ---------- model providers

def fake_cli(tmp_path, body):
    path = tmp_path / "cli"
    path.write_text("#!/usr/bin/env python3\nimport json, os, sys\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def test_claude_gets_no_tools_and_no_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_BIN", fake_cli(tmp_path, "print(json.dumps([sys.argv[1:], sys.stdin.read(), dict(os.environ)]))"))
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "secret-1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    args, data, env = json.loads(llm.ask("instructions", {"a": 1}))
    assert args[args.index("--tools") + 1] == "" and "--strict-mcp-config" in args and data == '{"a": 1}'
    assert "secret-1" not in env.values() and "ANTHROPIC_API_KEY" not in env


def test_codex_runs_with_tools_off(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_PROVIDER", "codex")
    monkeypatch.setenv("CODEX_BIN", fake_cli(
        tmp_path, "open(sys.argv[sys.argv.index('-o') + 1], 'w').write(json.dumps([sys.argv, sys.stdin.read()]))"))
    args, data = json.loads(llm.ask("instructions", "data"))
    assert {"shell_tool", "unified_exec", "code_mode_host", "multi_agent"} <= set(args)
    assert args[args.index("-s") + 1] == "read-only" and data.startswith("instructions") and data.endswith("data")


def test_failed_cli_is_an_outage(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_BIN", fake_cli(tmp_path, "sys.exit('usage limit reached')"))
    with pytest.raises(llm.Unavailable, match="usage limit"):
        llm.ask("x", "y")
    assert "usage limit" in "".join(dashsync.problems())


def test_openai_compatible_api(monkeypatch):
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            got.update(path=self.path, auth=self.headers["Authorization"],
                       body=json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            answer = json.dumps({"choices": [{"message": {"content": '<think>hm</think>{"ok": 1}'}}]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *a):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.handle_request, daemon=True).start()
    monkeypatch.setenv("AI_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1/")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    with pytest.raises(llm.Unavailable, match="AI_MODEL"):
        llm.ask("x", "y")
    monkeypatch.setenv("AI_MODEL", "m")
    assert llm.ask_json("instructions", "data") == {"ok": 1}
    assert got["path"] == "/v1/chat/completions" and got["auth"] == "Bearer k" and got["body"]["model"] == "m"
