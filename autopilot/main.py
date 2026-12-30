"""The long-running process of the autopilot container: the schedule, the Telegram bot, the letter worker.

RUN_EVERY_HOURS (2), RUN_HOURS (8-22), REPORT_AT (21:00) come from .env; the time zone is TZ.
"""
import os
import subprocess
import sys
import time

import dashsync
import settings
import tg_send

HERE = os.path.dirname(os.path.abspath(__file__))
EVERY = float(os.environ.get("RUN_EVERY_HOURS") or 2) * 3600
FROM, TO = (int(x) for x in (os.environ.get("RUN_HOURS") or "8-22").split("-"))
REPORT_AT = os.environ.get("REPORT_AT") or "21:00"
INBOX_EVERY = 1800
RUN_NOW = settings.state("run-now")


def job(script):
    print(f"{settings.now()} {script}", flush=True)
    subprocess.run([sys.executable, os.path.join(HERE, script)], check=False)


def due(marks, now, clock):
    """What to start now. marks: the last start of each job, clock: local struct_time."""
    today, hhmm = time.strftime("%Y-%m-%d", clock), time.strftime("%H:%M", clock)
    if os.path.exists(RUN_NOW):
        return "run"
    if FROM <= clock.tm_hour < TO and now - marks.get("run", 0) >= EVERY:
        return "run"
    if now - marks.get("inbox", 0) >= INBOX_EVERY:
        return "inbox"
    if hhmm >= REPORT_AT and marks.get("report") != today:
        return "report"
    return None


def main():
    settings.bootstrap()
    workers = {"letters.py": None, **({"bot.py": None} if tg_send.ready() else {})}
    marks, shown = settings.load_state("schedule.json", {}), None
    while True:
        for script, process in workers.items():
            if process is None or process.poll() is not None:
                workers[script] = subprocess.Popen([sys.executable, os.path.join(HERE, script)])
        try:
            problems = settings.problems()
        except Exception as exc:  # noqa: BLE001  a half-edited config file: wait for the fix
            problems = [f"config: {exc}"]
        if problems:  # filled in through the dashboard: the first run starts by itself
            if problems != shown:
                print("Жду настройки:\n- " + "\n- ".join(problems), flush=True)
                try:
                    dashsync.main()
                except Exception as exc:  # noqa: BLE001
                    print(f"dashboard: {exc}", file=sys.stderr, flush=True)
            shown = problems
            time.sleep(20)
            continue
        shown = None
        name = due(marks, time.time(), time.localtime())
        if name:
            if name == "run" and os.path.exists(RUN_NOW):
                os.remove(RUN_NOW)
            marks[name] = time.strftime("%Y-%m-%d") if name == "report" else time.time()
            settings.save_state("schedule.json", marks)
            job(f"{name}.py")
        time.sleep(20)


if __name__ == "__main__":
    main()
