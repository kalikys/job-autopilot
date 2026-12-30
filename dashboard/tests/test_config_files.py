import json

URL = "/api/settings/files/"


def test_first_start_creates_config(client, config):
    names = [f["name"] for f in client.get("/api/settings/files").json()]
    assert "prompts/prepare.md" in names and all((config / n).is_file() for n in names)


def test_edit_prompt_and_go_back(client, config):
    old = client.get(URL + "prompts/letter_style.md").json()
    assert old["is_default"] and old["versions"] == []
    new = client.put(URL + "prompts/letter_style.md", json={"text": "Пиши короче."}).json()
    assert not new["is_default"] and (config / "prompts/letter_style.md").read_text() == "Пиши короче."
    version = client.get("/api/settings/version", params={"name": "prompts/letter_style.md", "id": new["versions"][0]["id"]})
    assert version.json()["text"] == old["text"]
    assert client.get("/api/settings/default", params={"name": "prompts/letter_style.md"}).json()["text"] == old["text"]


def test_broken_files_are_refused(client, config):
    before = (config / "prompts/prepare.md").read_text()
    r = client.put(URL + "prompts/prepare.md", json={"text": before.replace("ANSWER", "")})
    assert r.status_code == 400 and "ANSWER" in r.json()["error"]
    assert (config / "prompts/prepare.md").read_text() == before
    assert client.put(URL + "profile.toml", json={"text": "[person"}).status_code == 400
    assert client.put(URL + "profile.toml", json={"text": "[person]\n[search]\ntitles=['(']"}).status_code == 400
    assert client.put(URL + "cv.json", json={"text": "{}"}).status_code == 400
    cv = json.loads((config / "cv.json").read_text())
    assert client.put(URL + "cv.json", json={"text": json.dumps(cv)}).status_code == 200


def test_only_listed_files(client):
    for name in ("../.env", "..%2f.env", "nope.md"):
        assert client.get(URL + name).status_code == 404
    assert client.get("/api/settings/version", params={"name": "cv.json", "id": "../../jobs.db"}).status_code == 404
