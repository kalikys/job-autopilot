import base64
import hmac
import ipaddress
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import autopilot, config_files, db, errors, jobs

ROOT = Path(__file__).resolve().parents[2]


def password_ok(header: str, expected: str) -> bool:
    """HTTP Basic, any user name. The browser asks for it once and remembers it."""
    try:
        given = base64.b64decode(header.removeprefix("Basic ")).split(b":", 1)[1]
    except (ValueError, IndexError):
        return False
    return hmac.compare_digest(given, expected.encode())


def host_ok(header: str) -> bool:
    """Only localhost, an IP address, the compose service name and the host of DASHBOARD_PUBLIC_URL.

    A web page can point its own domain at 127.0.0.1 (DNS rebinding) and read this API as its own origin;
    its Host header is then that domain, never an address from this list.
    """
    try:
        url = urlsplit("//" + header)
        host, _ = url.hostname or "", url.port
    except ValueError:
        return False
    if url.netloc != header or "@" in header:
        return False
    if host in {"localhost", "dashboard", urlsplit(os.environ.get("DASHBOARD_PUBLIC_URL", "")).hostname}:
        return True
    try:
        return bool(ipaddress.ip_address(host))
    except ValueError:
        return False


def create_app(db_path: str | None = None, static_dir: str | None = None, password: str | None = None) -> FastAPI:
    app = FastAPI(title="job-autopilot", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.db_path = db_path or os.environ.get("DASHBOARD_DB") or str(ROOT / "data" / "dashboard" / "jobs.db")
    Path(app.state.db_path).parent.mkdir(parents=True, exist_ok=True)
    config_files.bootstrap()
    db.init(app.state.db_path)
    conn = db.connect(app.state.db_path)
    conn.executescript(jobs.SCHEMA)
    jobs.seed(conn)
    conn.executescript(autopilot.SCHEMA)
    autopilot.migrate(conn)
    conn.commit()
    conn.close()
    app.state.files_dir = str(Path(app.state.db_path).parent / "files")  # CVs, letters, attachments
    app.state.history_dir = Path(app.state.db_path).parent / "config-history"
    errors.install(app)
    password = os.environ.get("DASHBOARD_PASSWORD", "") if password is None else password

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not host_ok(request.headers.get("host", "")):
            return JSONResponse({"error": "unknown host, see DASHBOARD_PUBLIC_URL"}, status_code=400)
        # scope["path"] is what the router matches; request.url is rebuilt from the Host header
        if request.scope["path"] != "/api/health":
            if password and not password_ok(request.headers.get("authorization", ""), password):
                return Response("password required", 401, {"WWW-Authenticate": 'Basic realm="job-autopilot"'})
            # Another site open in the same browser must not be able to change anything here.
            origin = request.headers.get("origin")
            if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != request.headers.get("host"):
                return JSONResponse({"error": "cross-origin request"}, status_code=403)
        return await call_next(request)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    app.include_router(jobs.router)
    app.include_router(autopilot.router)
    app.include_router(config_files.router)

    static = Path(static_dir or os.environ.get("STATIC_DIR") or ROOT / "dashboard" / "web" / "dist")
    index = static / "index.html"
    if (static / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/") or not index.is_file():
            raise HTTPException(404, "not found")
        file = static / path
        if path and file.is_file() and static.resolve() in file.resolve().parents:
            return FileResponse(file)
        return FileResponse(index)

    return app
