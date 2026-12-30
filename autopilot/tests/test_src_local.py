"""Tests for src_local.py: filters and parsers on inline fixtures, no network."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import places  # noqa: E402
import src_local as s  # noqa: E402


def test_relocation_destinations():
    assert s.reloc_ok("Лимассол (Кипр)")
    assert s.reloc_ok("Berlin germany _cu-europe")
    assert s.reloc_ok("USA")
    assert s.reloc_ok("Белград (Сербия)")
    assert s.reloc_ok("")  # unknown destination: the model reads the text
    assert not s.reloc_ok("Portugal _cu-europe")
    assert not s.reloc_ok("Lisbon")
    assert not s.reloc_ok("istanbul turkey _cu-europe")  # a banned country beats the generic "Europe"
    assert not s.reloc_ok("Дубай, ОАЭ")
    assert s.reloc_ok("Кипр или ОАЭ")  # a named allowed country wins


def test_titles():
    ok = places.title_ok
    assert ok("Senior DevOps Engineer")
    assert ok("Ведущий инженер DevOps")
    assert ok("Site Reliability Engineer")
    assert not ok("Руководитель группы разработки в ML Platform")
    assert not ok("Team Lead SRE")
    assert not ok("Product Owner, Trading Infrastructure")
    assert not ok("Стажёр DevOps")
    assert not ok("Маркетолог-аналитик")


def test_rub_and_abroad_rules():
    rub = {"currency": "RUB", "min": 200000}
    low = {"currency": "RUB", "min": 120000, "max": 180000}
    assert s.keep_ru("DevOps Engineer", "Сбер", low, True) == (False, "rub")
    assert s.keep_ru("DevOps Engineer", "Сбер", rub, False, "Офис в Москве") == (False, "rub")
    assert s.keep_ru("DevOps Engineer", "Сбер", rub, False, remote_ru=True) == (True, "")
    assert s.keep_ru("DevOps Engineer", "X", None, False, "Удалённо по РФ", remote_ru=True) == (True, "")
    assert s.keep_ru("DevOps Engineer", "Globex Soft", None, True) == (False, "company")
    assert s.keep_ru("DevOps Engineer", "X", None, False, "Офис в Москве, загрузить данные") == (False, "russia-only")
    assert s.keep_ru("DevOps Engineer", "X", None, False, "Работа из любой точки мира") == (True, "")
    assert s.keep_ru("DevOps Engineer", "X", {"currency": "EUR"}, False) == (True, "")
    assert s.keep_ru("DevOps Engineer", "X", None, False, "Релокация в Дубай, ОАЭ") == (False, "relocation-destination")
    assert s.keep_ru("DevOps Engineer", "X", None, False, "Релокация на Кипр") == (True, "")


def test_getmatch_place():
    world = {"location_requirements": [{"location_id": "_cu-world", "format": "remote", "ancestors": ["_cu-world"]}]}
    spain = {"location_requirements": [{"location_id": "spain", "format": "remote", "ancestors": ["_cu-europe"]}]}
    moscow = {"location_requirements": [{"location_id": "moscow__mo__russia", "format": "remote",
                                         "ancestors": ["moscow", "russia", "_cu-europe"]}]}
    cyprus = {"location_requirements": [{"location_id": "limassol", "format": "relocation_company", "city": "Лимассол",
                                         "country": "Кипр", "ancestors": ["cyprus", "_cu-europe"]}]}
    dubai = {"location_requirements": [{"location_id": "dubai", "format": "relocation_company", "city": "Дубай",
                                        "country": "ОАЭ", "ancestors": ["uae", "_cu-asia"]}]}
    assert s._getmatch_place(world)[0] is True
    assert s._getmatch_place(spain)[0] is False
    assert s._getmatch_place(moscow)[0] is False
    assert s._getmatch_place(moscow)[3] is True
    assert s._getmatch_place(cyprus)[:2] == (True, True)
    assert s._getmatch_place(dubai)[:2] == (False, False)


def test_geekjob_salary():
    assert s._geekjob_salary("5K — 5.5K $") == {"min": 5000, "max": 5500, "currency": "USD", "period": "month",
                                                 "raw": "5K — 5.5K $"}
    assert s._geekjob_salary("120K — 150K ₽")["currency"] == "RUB"
    assert s._geekjob_salary("") is None


def test_ld_job_and_ats_link():
    page = ('<html><script type="application/ld+json">' + json.dumps(
        {"@type": "JobPosting", "title": "DevOps", "description": "<p>Kubernetes</p>",
         "baseSalary": {"currency": "USD", "value": {"minValue": 2000, "maxValue": 3000, "unitText": "MONTH"}}})
            + '</script><a href="https://job-boards.greenhouse.io/acme/jobs/123456">Apply</a></html>')
    job = s.ld_job(page)
    assert job["title"] == "DevOps" and job["baseSalary"]["currency"] == "USD"
    assert s.ats_link(page) == "https://job-boards.greenhouse.io/acme/jobs/123456"
    assert s.ats_link('<a href="https://job-boards.greenhouse.io.evil.com/acme/jobs/1">') is None
    assert s.ld_job("<html>no json</html>") == {}
