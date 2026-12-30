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
