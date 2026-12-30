import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from api.main import create_app


EXAMPLE = Path(__file__).parents[2] / "config.example"


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    """Every test works on its own copy of the example config."""
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("CONFIG_EXAMPLE_DIR", str(EXAMPLE))
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    monkeypatch.setenv("DASHBOARD_PUBLIC_URL", "http://testserver")
    return tmp_path / "config"


@pytest.fixture
def client(tmp_path):
    app = create_app(db_path=str(tmp_path / "t.db"), static_dir=str(tmp_path / "nostatic"))
    with TestClient(app) as c:
        yield c


@pytest.fixture
def live_url(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(db_path=str(tmp_path / "live.db"), static_dir=str(tmp_path / "nostatic"))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(5)
