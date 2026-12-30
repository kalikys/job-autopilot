"""One run: reminders, new vacancies, scoring, preparation or sending, closed postings, the dashboard.

main.py starts it on a schedule; by hand: python run.py. Two runs never overlap.
"""
import fcntl
import sys
import traceback

import alive
import autoapply
import boards_collect
import dashsync
import followups
import hirify_collect
import settings


def collect():
    """Every collector fails on its own: an unavailable source becomes an entry in `errors`."""
    result = {"new": [], "left_for_next_run": 0, "errors": {}}
    for name, module in (("hirify", hirify_collect), ("boards", boards_collect)):
        try:
            part = module.collect()
        except Exception as exc:  # noqa: BLE001
            result["errors"][name] = f"{type(exc).__name__}: {exc}"[:300]
            continue
        for vacancy in part["new"]:
            vacancy.setdefault("source", "hirify")
        result["new"] += part["new"]
        result["left_for_next_run"] += part.get("left_for_next_run", 0)
        result["errors"].update(part.get("errors", {}))
    return result


def step(name, call, *args):
    try:
        return call(*args)
    except Exception:  # noqa: BLE001  one broken step must not cancel the others
        print(f"{name} failed:\n{traceback.format_exc()[-1500:]}", file=sys.stderr, flush=True)
        return None


def main():
    settings.bootstrap()
    lock = open(settings.state("run.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another run is in progress")
        return
    problems = settings.problems()
    if problems:
        print("Сначала заполни настройки:\n- " + "\n- ".join(problems))
        step("dashboard", dashsync.main)
        return
    step("followups", followups.main)
    data = step("collect", collect) or {"new": []}
    for source, error in (data.get("errors") or {}).items():
        print(f"source {source}: {error}", file=sys.stderr)
    print(f"new vacancies: {len(data['new'])}, left for the next run: {data.get('left_for_next_run', 0)}", flush=True)
    step("autoapply", autoapply.main, data)
    step("closed postings", alive.sweep, True)
    step("dashboard", dashsync.main)


if __name__ == "__main__":
    main()
