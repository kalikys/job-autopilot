from fastapi.testclient import TestClient

from api.main import create_app


def test_password(tmp_path):
    app = create_app(db_path=str(tmp_path / "t.db"), static_dir=str(tmp_path), password="п@роль")
    with TestClient(app) as c:
        assert c.get("/api/health").status_code == 200
        r = c.get("/api/jobs/summary")
        assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Basic")
        import base64
        good = "Basic " + base64.b64encode("me:п@роль".encode()).decode()
        assert c.get("/api/jobs/summary", headers={"Authorization": good}).status_code == 200
        assert c.get("/api/jobs/summary", auth=("me", "wrong")).status_code == 401
        assert c.get("/api/jobs/summary", headers={"Authorization": "Basic !"}).status_code == 401


def test_other_sites_cannot_write(client):
    body = {"company": "A", "title": "B"}
    assert client.post("/api/jobs/applications", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/jobs/applications", json=body, headers={"Origin": "http://testserver"}).status_code == 201


def test_spa_fallback(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "index.html").write_text("<html>spa</html>")
    app = create_app(db_path=str(tmp_path / "t.db"), static_dir=str(tmp_path))
    with TestClient(app) as c:
        assert c.get("/assets/app.js").text == "console.log(1)"
        assert "spa" in c.get("/jobs/autopilot").text
        assert c.get("/api/nope").status_code == 404


def test_host_header(tmp_path, client):
    app = create_app(db_path=str(tmp_path / "h.db"), static_dir=str(tmp_path), password="secret")
    with TestClient(app) as c:
        for host in ("x/api/health?", "localhost/api/health?", "127.0.0.1#", "a@localhost", "evil.example", ""):
            r = c.get("/api/jobs/summary", headers={"Host": host})
            assert r.status_code in (400, 401), host
    for host, status in (("evil.example", 400), ("localhost.evil.example:8790", 400), ("localhost:8790", 200),
                         ("192.168.0.5:8790", 200), ("[::1]:8790", 200), ("dashboard:8790", 200)):
        assert client.get("/api/jobs/summary", headers={"Host": host}).status_code == status, host
