"""Fills an EMPTY dashboard with made-up vacancies and applications, to look around or take screenshots.

python scripts/demo.py [http://127.0.0.1:8790]
"""
import json
import sys
import urllib.request
from datetime import datetime, timedelta

URL = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8790").rstrip("/")
NOW = datetime.now().astimezone()
RU = ("Здравствуйте! У вас 40 сервисов переезжают в Kubernetes, похожий переезд я недавно закончил.\n\n"
      "В Contoso Bank я перевёл 14 сервисов на Helm-чарты, релизы стали выходить несколько раз в день вместо одного "
      "раза в две недели (GitLab CI, ArgoCD). Мониторинг собрал с нуля на Prometheus и Grafana.\n\n"
      "Могу созвониться в любой день на этой неделе.\n\nАлексей\ngithub.com/example")
EN = ("Hi! You are moving 40 services to Kubernetes, and I finished a similar move recently.\n\n"
      "At Contoso Bank I moved 14 services to Helm charts and took releases from once in two weeks to several a day "
      "(GitLab CI, ArgoCD). I built the monitoring from scratch on Prometheus and Grafana.\n\n"
      "Happy to talk any day this week.\n\nAlex\ngithub.com/example")


def call(method, path, body=None):
    req = urllib.request.Request(URL + path, json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json"}, method=method)
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def at(days, minutes=40):
    return NOW - timedelta(days=days, minutes=minutes)


def vacancy(n, company, title, status, score, days=0, **extra):
    when = at(days, 20 + n % 9 * 7)
    return {"vid": f"demo-{n}", "company": company, "title": title, "status": status, "score": score,
            "date": when.strftime("%Y-%m-%d"), "at": when.isoformat(timespec="minutes"), "lang": "en",
            "url": f"https://jobs.example.com/{n}", "source": "remotive", **extra}


def main():
    if call("GET", "/api/jobs/applications"):
        sys.exit("Дашборд не пустой, демо-данные не добавляю.")
    ready = {"letter": EN, "letter_ru": RU, "letter_en": EN, "channel": "link"}
    rows = [
        vacancy(1, "Northwind Cloud", "Senior DevOps Engineer", "manual", 5, country="Германия", visa="yes",
                reason="Kubernetes, Helm, GitLab CI закрыты; переезд с визой", detail="https://jobs.example.com/1",
                salary="EUR 5,500 gross per month (EUR 66,000 per year), negotiable",
                salary_note="верх рынка Берлина для senior", **ready),
        vacancy(2, "Tailspin Toys", "Platform Engineer", "manual", 4, country="Нидерланды",
                reason="стек совпадает, Go только желателен", detail="https://jobs.example.com/2",
                salary="EUR 4,500 per month (EUR 54,000 per year), negotiable", salary_note="удалёнка, крупная компания", **ready),
        vacancy(3, "Litware", "DevOps-инженер", "manual", 4, country="Кипр", reason="всё есть в фактах, удалёнка из любой страны",
                **{**ready, "channel": "telegram"}, detail="@litware_hr_example", tg_handle="@litware_hr_example",
                tg_ru="Здравствуйте! Я Алексей, DevOps-инженер, 5 лет опыта. Пишу про вакансию DevOps-инженера в Litware.",
                tg_en="Hi! I'm Alex, a DevOps engineer with 5 years of experience. I'm writing about the DevOps role at Litware."),
    ]
    reasons = ["только из США", "только из США", "нужен GCP в продакшене", "руководитель команды", "нужен немецкий C1",
               "нет текста", "зарплата ниже 3000 EUR", "разработка на Java"]
    names = ["Adatum", "Wingtip", "Proseware", "Lucerne", "Fourth Coffee", "Margie Travel", "Trey Research", "Woodgrove"]
    for i, reason in enumerate(reasons * 3):
        rows.append(vacancy(10 + i, names[i % 8], "DevOps Engineer", "skipped", 1 + i % 2, days=i % 7, reason=reason))
    for i in range(14):
        rows.append(vacancy(50 + i, f"{names[i % 8]} {'Labs' if i < 8 else 'Group'}", ["SRE", "DevOps Engineer", "Platform Engineer"][i % 3],
                            "sent", 3 + i % 3, days=[0, 1, 1, 1, 2, 3, 3, 3, 3, 4, 5, 5, 6, 6][i], channel=["ats:greenhouse", "email", "ats:lever"][i % 3], letter=EN))
    events = [
        {"key": "e1", "kind": "interview", "company": "Adatum Labs", "summary": "Зовут на созвон в четверг, 30 минут с техлидом"},
        {"key": "e2", "kind": "question", "company": "Wingtip Labs", "summary": "Спрашивают, когда можно выйти"},
        {"key": "e3", "kind": "rejection", "company": "Lucerne Labs", "summary": "Взяли другого кандидата"},
    ]
    for n, e in enumerate(events):
        e.update(at=at(n).isoformat(timespec="minutes"), date=at(n).strftime("%Y-%m-%d"), channel="email")
    call("POST", "/api/autopilot/sync", {"vacancies": rows, "events": events, "meta": {"mode": "review", "paused": "0"}})

    pool = [("Contoso Pharma", "DevOps Engineer", "interview", 9), ("Humongous Insurance", "SRE", "replied", 6),
            ("Alpine Ski House", "Platform Engineer", "sent", 8), ("Coho Winery", "DevOps Engineer", "draft", 0),
            ("City Power", "Infrastructure Engineer", "offer", 15)]
    for company, title, status, days in pool:
        call("POST", "/api/jobs/applications", {
            "company": company, "title": title, "status": status, "platform": "linkedin", "fit": 4, "work_format": "удалёнка",
            "applied_at": None if status == "draft" else at(days).strftime("%Y-%m-%d"), "salary": "от 4000 EUR",
            "vacancy_text": "Kubernetes, Helm, Terraform, GitLab CI. Remote in Europe.",
            "contact": {"name": "Marta Example", "company": company, "role": "Recruiter"} if status == "interview" else None})
    print("Готово:", URL + "/jobs/autopilot")


if __name__ == "__main__":
    main()
