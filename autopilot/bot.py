"""Telegram side of the autopilot: commands, and answers about vacancies. Serves one chat only.

Commands run plain code. Any other text is answered by the model without tools: it gets the candidate
facts, the vacancy from the message being replied to, the recent chat, and can only write text back.
"""
import html
import os
import subprocess
import sys
import time

import applications
import dashsync
import followups
import llm
import report
import settings
from tg_send import call, ready, send

PAUSED = settings.state("autoapply-paused")
HELP = ("Ищу вакансии, готовлю CV и письмо под каждую. Готовое лежит на дашборде.\n\n"
        "/stats: отчёт за сегодня\n"
        "/run: проверить новые вакансии сейчас\n"
        "/pause и /resume: остановить и продолжить автопилот\n"
        "/log: отклики за неделю и всё, что ждёт ответа\n"
        "/add Компания — Позиция — канал: записать отклик, отправленный без меня\n\n"
        "Ответь на сообщение с вакансией или пришли ссылку на неё: перепишу письмо, "
        "подготовлю ответ рекрутеру, объясню оценку.")


def on_button(query):
    """Buttons under a follow-up reminder: st:<record id>:<status>."""
    done = {"callback_query_id": query["id"]}
    if query["data"].startswith("st:"):
        _, record_id, status = query["data"].split(":", 2)
        record = applications.update(record_id, status=status)
        label = applications.STATUS.get(status, status)
        call("editMessageReplyMarkup", {
            "chat_id": query["message"]["chat"]["id"], "message_id": query["message"]["message_id"],
            "reply_markup": {"inline_keyboard": [[{"text": f"Записал: {label}", "callback_data": "noop"}]]}})
        done["text"] = "Записал" if record else "Не нашёл запись"
    call("answerCallbackQuery", done)


def vacancy_in(text):
    """The vacancy whose link is in the text, from the ledger, when there is exactly one."""
    found = {vid: rec for vid, rec in settings.load_state("autoapply.json", {}).items()
             if rec.get("url") and rec["url"] in text}
    if len(found) != 1:
        return None
    vid, rec = next(iter(found.items()))
    return {**settings.load_state(f"vacancies/{vid}.json", {}), "score": rec.get("score"),
            "reason": rec.get("reason"), "letter": rec.get("letter")}


def links(message):
    """Text of a message plus the addresses hidden behind its links."""
    urls = [e.get("url") or "" for e in message.get("entities") or []]
    return " ".join([message.get("text") or "", *urls])


def command(text):
    """Runs a command; returns False for ordinary text."""
    name = text.split()[0].split("@")[0].lower()
    if name in ("/start", "/help"):
        send(html.escape(HELP))
    elif name == "/log":
        records = applications.load()
        low, high = followups.week_target()
        send(f"📊 За 7 дней откликов: <b>{len(applications.this_week(records))}</b> (норма {low}–{high}).\n\n"
             "<b>Ждут ответа или в процессе:</b>\n"
             f"{html.escape(applications.render(records, only_open=True) or 'нет')}")
    elif name == "/add":
        parsed = applications.parse_add(text[4:].strip())
        if not parsed:
            send("Формат: /add Компания — Позиция — канал (канал можно не писать)")
            return True
        rec = applications.add(*parsed)
        send(f"Записал: {html.escape(rec['company'])} — {html.escape(rec['title'])} · {html.escape(rec['channel'])}")
    elif name == "/pause":
        open(PAUSED, "w").close()
        dashsync.main()
        send("⏸ Пауза: новые вакансии оцениваю, но не готовлю и не отправляю. /resume, чтобы продолжить.")
    elif name == "/resume":
        if os.path.exists(PAUSED):
            os.remove(PAUSED)
        dashsync.main()
        send("▶️ Снова работаю. Очередь разберу в ближайший запуск.")
    elif name == "/stats":
        report.main()
    elif name == "/run":
        open(settings.state("run-now"), "w").close()  # main.py picks it up
        send("Проверяю. Новое появится на дашборде через несколько минут.")
    else:
        return False
    return True


def on_text(message):
    text = message["text"].strip()
    if text.startswith("/") and command(text):
        return
    history = settings.load_state("chat.json", [])[-10:]
    replied = message.get("reply_to_message") or {}
    context = {"recent_chat": history, "message": text}
    if replied.get("text"):
        context["message_being_replied_to"] = replied["text"]
    vacancy = vacancy_in(links(message)) or vacancy_in(links(replied))
    if vacancy:
        context["vacancy"] = vacancy
    call("sendChatAction", {"chat_id": message["chat"]["id"], "action": "typing"})
    try:
        answer = llm.ask(settings.read("candidate.md") + "\n\n" + settings.prompt("chat"), context, timeout=300)
    except subprocess.TimeoutExpired:
        answer = ""
    except llm.Unavailable as exc:
        answer = f"⚠️ Модель не ответила: {html.escape(str(exc)[:300])}"
    answer = answer or "⚠️ Модель не успела ответить, попробуй ещё раз."
    send(answer, reply_to=message["message_id"])
    settings.save_state("chat.json", (history + [{"user": text, "assistant": answer}])[-10:])


def main():
    if not ready():
        sys.exit("telegram: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")
    owner = int(settings.secret("TELEGRAM_CHAT_ID"))
    offset = settings.load_state("bot-offset.json", 0)
    while True:
        try:
            updates = call("getUpdates", {"offset": offset, "timeout": 50,
                                          "allowed_updates": ["message", "callback_query"]}, timeout=70)
        except Exception as exc:  # noqa: BLE001  the URL carries the token, so only the error type is logged
            print(f"getUpdates failed: {type(exc).__name__} {getattr(exc, 'code', '')}", file=sys.stderr, flush=True)
            time.sleep(5)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            settings.save_state("bot-offset.json", offset)  # before handling: a crashing update is not retried forever
            try:
                query, message = update.get("callback_query"), update.get("message") or {}
                if query and query["from"]["id"] == owner and query.get("message"):
                    on_button(query)
                elif (message.get("text") and message["chat"]["id"] == owner
                      and (message.get("from") or {}).get("id") == owner):
                    on_text(message)
            except Exception as exc:  # noqa: BLE001
                print(f"update {update['update_id']} failed: {type(exc).__name__} {getattr(exc, 'code', '')}",
                      file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
