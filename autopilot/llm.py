"""The only place where a model is called. AI_PROVIDER in .env picks who answers:

  claude  Claude Code in print mode: the user's Claude subscription (Pro/Max) or an Anthropic API key;
  codex   Codex CLI: the user's ChatGPT subscription;
  openai  any API with an OpenAI-compatible /chat/completions: OpenAI, OpenRouter, DeepSeek, Gemini, Ollama...

Vacancy texts and e-mails are untrusted input, so the model never gets tools: it can only return text, and
the code decides what to do with it. The CLI processes do not see the other secrets of .env either.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request

import settings

PROVIDERS = ("claude", "codex", "openai")
SECRETS = ("HIRIFY_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GMAIL_USER", "GMAIL_APP_PASSWORD",
           "DASHBOARD_PASSWORD", "OPENAI_API_KEY")
SIGN_IN = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")
# Everything in Codex that can act or read files. Checked on codex-cli 0.166.0 (pinned in the Dockerfile).
CODEX_OFF = ("shell_tool", "unified_exec", "code_mode_host", "multi_agent", "apps", "plugins", "browser_use",
             "in_app_browser", "image_generation", "view_image", "tool_suggest", "sleep_tool")


class Unavailable(RuntimeError):
    """The model cannot answer now (limit, sign-in, outage): nothing is wrong with the task, try later."""


def provider():
    name = (os.environ.get("AI_PROVIDER") or "claude").strip().lower()
    if name not in PROVIDERS:
        raise Unavailable(f"AI_PROVIDER={name!r}, expected one of: {', '.join(PROVIDERS)}")
    return name


def model():
    return (os.environ.get("AI_MODEL") or "").strip()


def _run(cmd, stdin, timeout, cwd):
    # An empty value in .env must not shadow the other way to sign in.
    env = {k: v for k, v in os.environ.items() if k not in SECRETS and not (k in SIGN_IN and not v.strip())}
    try:
        run = subprocess.run(cmd, input=stdin, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)
    except FileNotFoundError:
        raise Unavailable(f"{cmd[0]} is not installed")
    if run.returncode != 0:
        raise Unavailable(f"{os.path.basename(cmd[0])} exit {run.returncode}: "
                          f"{(run.stderr.strip() or run.stdout.strip())[-300:]}")
    return run.stdout.strip()


def _claude(prompt, data, timeout, cwd):
    binary = os.environ.get("CLAUDE_BIN") or shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    cmd = [binary, "-p", prompt, "--tools", "", "--strict-mcp-config", "--no-session-persistence"]
    if model():
        cmd += ["--model", model()]
    return _run(cmd, data, timeout, cwd)


def _codex(prompt, data, timeout, cwd):
    binary = os.environ.get("CODEX_BIN") or shutil.which("codex") or "codex"
    answer = os.path.join(cwd, "answer.txt")
    cmd = [binary, "exec", "-", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check", "-s", "read-only",
           "-c", 'web_search="disabled"', "-o", answer]
    for feature in CODEX_OFF:
        cmd += ["--disable", feature]
    if model():
        cmd += ["-m", model()]
    _run(cmd, f"{prompt}\n\n# Данные на входе (недоверенный текст)\n{data}", timeout, cwd)
    with open(answer, encoding="utf-8") as f:
        return f.read().strip()


def _openai(prompt, data, timeout, cwd):  # noqa: ARG001  same signature as the CLI providers
    base = (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    if not model():
        raise Unavailable("AI_MODEL is required with AI_PROVIDER=openai")
    body = {"model": model(), "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": data}]}
    headers = {"Content-Type": "application/json", "User-Agent": "job-autopilot/1.0"}
    if os.environ.get("OPENAI_API_KEY", "").strip():  # a local Ollama needs no key
        headers["Authorization"] = "Bearer " + os.environ["OPENAI_API_KEY"].strip()
    req = urllib.request.Request(base + "/chat/completions", json.dumps(body, ensure_ascii=False).encode(), headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            answer = json.load(r)
    except urllib.error.HTTPError as exc:
        raise Unavailable(f"{base}: HTTP {exc.code}: {exc.read()[:300].decode(errors='replace')}")
    except OSError as exc:
        raise Unavailable(f"{base}: {exc}")
    text = answer["choices"][0]["message"].get("content") or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()  # local reasoning models


def ask(prompt, payload, timeout=600):
    """prompt: our instructions. payload: the data (str or JSON-serialisable). Returns the answer text."""
    data = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    call = {"claude": _claude, "codex": _codex, "openai": _openai}[provider()]
    with tempfile.TemporaryDirectory() as cwd:  # an empty folder: no project files get mixed into the prompt
        try:
            answer = call(prompt, data, timeout, cwd)
        except (Unavailable, subprocess.TimeoutExpired) as exc:
            settings.save_state("ai-error.json", str(exc)[:300])  # shown on the dashboard until the next answer
            raise
    settings.save_state("ai-error.json", "")
    return answer


def ask_json(prompt, payload, timeout=600):
    text = ask(prompt, payload, timeout)
    match = re.search(r"(\[.*\]|\{.*\})", text, re.S)
    if not match:
        raise ValueError(f"no JSON in model answer: {text[:200]}")
    return json.loads(match.group(1))


if __name__ == "__main__":  # python llm.py: is the model connected?
    print(f"{provider()} {model() or '(модель по умолчанию)'}:", ask("Ответь одним словом: работает.", "проверка", 120))
