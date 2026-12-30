#!/usr/bin/env python3
"""Evening report of the application autopilot, sent to Telegram at REPORT_AT.

Today: how many applications went out and where, what was skipped and why, answers that came in
(interviews first), and the manual queue: vacancies whose only contact is a Telegram handle, a site
without a supported form, or a mailbox that is not connected yet. Everything goes in one message;
the tailored CVs and letters for the manual queue are on the dashboard. Then totals.
"""
import collections
import html
import os
import sys
import time

import hirify_collect
import settings
from dashboard import PUBLIC_URL
from tg_send import DRY, send

DASHBOARD = PUBLIC_URL + "/jobs/autopilot"
KIND = {"interview": "🎉 интервью", "offer": "🏆 оффер", "question": "❓ вопрос", "rejection": "✖️ отказ",
        "other": "✉️ ответ"}


def esc(s):
    return html.escape(str(s or ""), quote=False)


def link(r):
    title = esc(f"{r.get('company') or '?'} — {r.get('title') or '?'}")
    return f'<a href="{html.escape(r["url"])}">{title}</a>' if r.get("url") else title


def main(day=None):
    day = day or time.strftime("%Y-%m-%d")
    ledger = settings.load_state(f"autoapply{'-dry' if DRY else ''}.json", {})
    events = settings.load_state("events.json", [])
    today = [r for r in ledger.values() if r.get("date") == day]
    sent = [r for r in today if r.get("status") == "sent"]
    manual = [(k, r) for k, r in ledger.items() if r.get("date") == day and r.get("status") == "manual"]
    failed = [r for r in today if r.get("status") == "failed"]
    skipped = [r for r in today if r.get("status") == "skipped"]
    queued = sum(1 for r in ledger.values() if r.get("status") == "queued")
    answers = [e for e in events if e.get("date") == day]

    by_channel = collections.Counter((r.get("channel") or "?").split(":")[0] for r in sent)
    channels = ", ".join(f"{k} {v}" for k, v in by_channel.most_common()) or "—"
    lines = [f"📊 <b>Отклики за {day[8:]}.{day[5:7]}</b>",
             f"Отправлено: <b>{len(sent)}</b> ({channels})",
             f"Ответов: <b>{len(answers)}</b> · интервью: <b>{sum(e['kind'] == 'interview' for e in answers)}</b>"
             f" · отказов: {sum(e['kind'] == 'rejection' for e in answers)}",
             f"Вручную: {len(manual)} · ошибки: {len(failed)} · отсеяно: {len(skipped)} · в очереди: {queued}"]
    if answers:
        lines.append("\n<b>Ответы:</b>")
        order = ["offer", "interview", "question", "rejection", "other"]
        for e in sorted(answers, key=lambda e: order.index(e["kind"]) if e["kind"] in order else 9):
            lines.append(f"{KIND.get(e['kind'], e['kind'])} · {esc(e.get('company'))}: {esc(e.get('summary'))}")
    if sent:
        lines.append("\n<b>Отправлено:</b>")
        for r in sorted(sent, key=lambda r: -(r.get("score") or 0)):
            lines.append(f"• {r.get('score')}/5 {link(r)} · {esc(r.get('channel'))}")
    if failed:
        lines.append("\n<b>Не получилось:</b>")
        for r in failed:
            lines.append(f"• {link(r)}: {esc((r.get('detail') or '')[:120])}")
    if skipped:
        reasons = collections.Counter(r.get("reason") or "?" for r in skipped)
        lines.append("\n<b>Отсеяно</b> (" + str(len(skipped)) + "), примеры причин:")
        for reason, n in reasons.most_common(5):
            lines.append(f"• {esc(reason)}" + (f" ×{n}" if n > 1 else ""))

    if manual:
        lines.append(f"\n<b>✋ Отправь сам</b> ({len(manual)}), CV и письма: {DASHBOARD}")
        top = sorted((r for _, r in manual), key=lambda r: -(r.get("score") or 0))
        for r in top[:10]:
            where = r.get("detail") or ""
            where = "" if not where or where == r.get("url") else f" · {esc(where[:80])}"
            lines.append(f"• {r.get('score')}/5 {link(r)}{where}")
        if len(top) > 10:
            lines.append(f"…и ещё {len(top) - 10} на дашборде")

    records = settings.load_state("applications.json", [])
    auto = [r for r in records if "автопилот" in (r.get("channel") or "")]
    if auto:
        st = collections.Counter(r.get("status") for r in auto)
        lines.append(f"\n<b>Всего с автопилотом:</b> {len(auto)} откликов · ответили {st['reply']} · "
                     f"интервью {st['interview']} · офферов {st['offer']} · отказов {st['rejected']}")
    try:
        q = hirify_collect.api("/me")["data"]["quota"]
        lines.append(f"Hirify осталось: откликов {q['apply']['remaining']}, раскрытий {q['reveal']['remaining']}")
    except Exception:  # noqa: BLE001
        pass
    if os.path.exists(settings.state("autoapply-paused")):
        lines.append("\n⏸ Автопилот на паузе (/resume — продолжить)")
    send("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
