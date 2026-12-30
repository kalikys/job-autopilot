import sqlite3
from datetime import datetime, timezone

from fastapi import Request
from fastapi.routing import APIRoute

def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(path: str) -> sqlite3.Connection:
    # One connection per request, but FastAPI may open it and use it in different threadpool threads.
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    # SQLite's own lower()/LIKE fold only ASCII; search needs Cyrillic too.
    conn.create_function("ulower", 1, lambda s: s.lower() if isinstance(s, str) else s, deterministic=True)
    return conn


def init(path: str) -> None:
    conn = connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.close()


def get_db(request: Request):
    conn = connect(request.app.state.db_path)
    request.state.db = conn
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


class CommitRoute(APIRoute):
    """Commits before the response goes out.

    FastAPI runs the code after `yield` in get_db only once the response has been sent, so a client that
    chains requests (create a contact, then link it) could read before the commit and get a 404.
    """

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def run(request: Request):
            response = await handler(request)
            conn = getattr(request.state, "db", None)
            if conn is not None and response.status_code < 400:
                conn.commit()
            return response

        return run
