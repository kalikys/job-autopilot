"""HTTP client of the dashboard, shared by every module."""
import base64
import json
import os
import urllib.request

URL = os.environ.get("DASHBOARD_URL", "http://127.0.0.1:8790").rstrip("/")
PUBLIC_URL = os.environ.get("DASHBOARD_PUBLIC_URL", "http://localhost:8790").rstrip("/")  # for links in Telegram


def request(method, path, body=None, content_type="application/json", timeout=30):
    data = body if body is None or isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
    headers = {"Content-Type": content_type}
    password = os.environ.get("DASHBOARD_PASSWORD", "")
    if password:
        headers["Authorization"] = "Basic " + base64.b64encode(f"autopilot:{password}".encode()).decode()
    req = urllib.request.Request(URL + path, data, headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return None if r.status == 204 else json.load(r)
