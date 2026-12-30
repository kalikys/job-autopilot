#!/usr/bin/env python3
"""Daily reminders from the application log (run by run.py).

- Applications without an answer for 7 and then 14 days are listed in one reminder with ready follow-up
  texts.
- Hirify applications (its own and the tracker) are pulled into the log; a stage change is reported.
- On Monday the first run of the day also sends the weekly count against the 5-10 target.
Follow-up texts are fixed templates, not model output: they are short and must read like a person wrote them.
"""
import html
import os
import re
import sys
import time

import applications
import hirify_collect
import settings
from tg_send import DRY, ready, send

WEEKLY_MARK = settings.state("weekly-sent")
MONTHS_RU = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
             "ноября", "декабря"]


def week_target():
    return settings.section("limits").get("week_target") or (5, 10)


def follow_up_text(record, mark):
    names = settings.variables()
    when = time.strptime(record["date"], "%Y-%m-%d")
    if re.search(r"[а-яА-ЯёЁ]", record["title"] + record["company"]):
        day = f"{when.tm_mday} {MONTHS_RU[when.tm_mon - 1]}"
        if mark == 7:
            return (f"Здравствуйте! {day} я отправлял(а) отклик на вакансию «{record['title']}». Подскажите, она ещё "
                    f"актуальна? Мне по-прежнему интересно, могу созвониться на этой неделе.\n\n{names['first_name_ru']}")
        return (f"Здравствуйте! Ещё раз по моему отклику на «{record['title']}». Если позицию уже закрыли, "
                f"напишите, пожалуйста, пару слов, мне так проще планировать. Спасибо!\n\n{names['first_name_ru']}")
    day = time.strftime("%B ", when) + str(when.tm_mday)
    if mark == 7:
        return (f"Hi, I applied for the {record['title']} role on {day}. Is it still open? I'm still interested "
                f"and can talk any day this week.\n\n{names['first_name']}")
    return (f"Hi, following up once more on my application for {record['title']}. If the role is already "
            f"filled, a short note would help me plan. Thanks!\n\n{names['first_name']}")


def reminders():
    """All due follow-ups in one message."""
    if not ready() and not DRY:
        return
    records = applications.load()
    due = list(applications.due_followups(records))
    if not due:
        return
    lines = [f"⏰ <b>Без ответа</b> ({len(due)}), напиши повторно в тот же канал:"]
    for record, mark in due:
        name = f"{html.escape(record['company'])} — {html.escape(record['title'])}"
        if record.get("url"):
            name = f'<a href="{html.escape(record["url"])}">{name}</a>'
        lines.append(f"\n• {mark} дн. · {name} · {html.escape(record['channel'])}\n"
                     f"<blockquote expandable>{html.escape(follow_up_text(record, mark), quote=False)}</blockquote>")
    send("\n".join(lines))
    if not DRY:
        for record, mark in due:
            applications.update(record["id"], reminded=record["reminded"] + [mark])


def hirify_changes():
    """Brings Hirify applications into the log and reports stage changes (new entries stay silent)."""
    try:
        changes = applications.sync_hirify(hirify_collect.api) if hirify_collect.enabled() and not DRY else []
    except Exception as exc:
        print(f"hirify sync failed: {type(exc).__name__}", file=sys.stderr)
        return
    moved = [c for c in changes if c[2] is not None]
    if moved:
        lines = [f"• {html.escape(company)} — {html.escape(title)}: {applications.STATUS.get(new, new)}"
                 for company, title, _, new in moved]
        send("🔔 <b>Изменился статус на hirify:</b>\n" + "\n".join(lines))


def weekly():
    week = time.strftime("%G-%V")
    if time.strftime("%u") != "1" or (os.path.exists(WEEKLY_MARK) and open(WEEKLY_MARK).read() == week):
        return
    records = applications.load()
    done = len(applications.this_week(records))
    low, high = week_target()
    verdict = "норма выполнена" if done >= low else f"до нормы ещё {low - done}"
    open_list = applications.render(records, only_open=True) or "нет"
    send(f"📊 <b>Неделя:</b> откликов {done} из {low}–{high}, {verdict}.\n\n<b>В работе:</b>\n"
         f"{html.escape(open_list)}")
    if not DRY:
        with open(WEEKLY_MARK, "w") as f:
            f.write(week)


def main():
    hirify_changes()
    reminders()
    weekly()


if __name__ == "__main__":
    main()
