"""End-to-end live check against a running Free-Ares server.

Creates a project, starts one real task with a free model, follows it to the end
and prints the outcome. Costs nothing: it only runs when the free quota allows
and never falls back to a paid model.

    FREEARES_URL=http://127.0.0.1:8000 FREEARES_PASSWORD=... python scripts/live_smoke.py

Exit codes: 0 run finished ok, 1 run failed, 2 quota/auth/transport problem.
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = (os.environ.get("FREEARES_URL") or "http://127.0.0.1:8000").rstrip("/")
PASSWORD = os.environ.get("FREEARES_PASSWORD") or os.environ.get("FREEAGENT_ADMIN_PASSWORD") or ""
USER = os.environ.get("FREEARES_USER") or "admin"
GOAL = os.environ.get("FREEARES_GOAL") or (
    "Create greet.py that prints a greeting, and README.md with one line on how to run it."
)
TERMINAL = {"done", "failed", "stopped", "interrupted"}


def _opener() -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(opener, method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        request.add_header("Content-Type", "application/json")
    with opener.open(request, timeout=30) as response:
        return json.loads(response.read() or b"{}")


def main() -> int:
    if not PASSWORD:
        print("set FREEARES_PASSWORD (the admin password of the server)")
        return 2
    opener = _opener()
    try:
        call(opener, "POST", "/api/auth/login", {"username": USER, "password": PASSWORD})
        project = call(
            opener, "POST", "/api/projects", {"name": f"live smoke {int(time.time())}", "goal": GOAL}
        )["project"]
        run_id = call(opener, "POST", f"/api/projects/{project['id']}/runs", {"goal": GOAL})["run_id"]
        print(f"project {project['id']} · run {run_id} started")
        deadline = time.time() + float(os.environ.get("FREEARES_TIMEOUT", "600"))
        run: dict = {}
        while time.time() < deadline:
            run = call(opener, "GET", f"/api/runs/{run_id}")["run"]
            if run["status"] in TERMINAL:
                break
            time.sleep(5)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:400]
        print(f"HTTP {exc.code}: {detail}")
        return 2
    except Exception as exc:  # noqa: BLE001 - smoke script reports, never hides
        print(f"{type(exc).__name__}: {exc}")
        return 2

    print(f"status      : {run.get('status')}")
    print(f"requests    : {run.get('requests')}   cost: ${float(run.get('cost_usd') or 0):.4f}")
    if run.get("error"):
        print(f"error       : {run['error']}")
    report = run.get("report") or {}
    for result in report.get("results", []):
        print(
            f"  {result.get('agent'):<10} {result.get('model','')[:40]:<40} "
            f"ok={result.get('ok')} files={result.get('files')}"
        )
    if run.get("status") == "done":
        print("files on disk:", [item["path"] for item in call(opener, "GET", f"/api/projects/{project['id']}/tree")["tree"]])
        print(f"open {BASE}/#/p/{project['id']}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
