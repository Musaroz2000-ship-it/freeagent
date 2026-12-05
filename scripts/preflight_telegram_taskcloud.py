#!/usr/bin/env python3
"""Read-only preflight for the Telegram bot and the cloud computer.

It never starts a sandbox, never sends a Telegram message and never prints a
token. The selected backend is TaskCloud or E2B (FREEAGENT_CLOUD_BACKEND).
Run it after exporting the same environment the server and bot use:

    set -a; . ./.env; set +a
    python scripts/preflight_telegram_taskcloud.py

Exit code 0 means no hard failure (warnings are allowed), 1 means at least one
check failed.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OK = "OK"
WARN = "WARN"
FAIL = "FAIL"
_results: list[tuple[str, str, str]] = []


def report(name: str, state: str, detail: str = "") -> None:
    _results.append((name, state, detail))
    print(f"[{state:4}] {name}" + (f": {detail}" if detail else ""))


def check(name: str, fn: Callable[[], tuple[str, str]]) -> None:
    try:
        state, detail = fn()
    except Exception as exc:  # noqa: BLE001 - a preflight must keep going
        state, detail = FAIL, f"{type(exc).__name__}: {exc}"
    report(name, state, detail)


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


def _health() -> tuple[str, str]:
    base = _env("FREEAGENT_API_URL") or "http://127.0.0.1:8000"
    url = base.rstrip("/") + "/api/health"
    try:
        with urllib.request.urlopen(url, timeout=8) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        return WARN, f"server is not reachable at {base} ({exc.reason})"
    return OK, (
        f"{data.get('product')} {data.get('version')} at {base}; "
        f"cloud_configured={data.get('cloud_configured')}, "
        f"cloud_provider={data.get('cloud_provider')}"
    )


def _login() -> tuple[str, str]:
    base = _env("FREEAGENT_API_URL") or "http://127.0.0.1:8000"
    password = _env("FREEAGENT_API_PASSWORD")
    if not password:
        data_dir = Path(_env("FREEAGENT_DATA_DIR") or ROOT / "data")
        password_file = data_dir / "admin-password.txt"
        if password_file.is_file():
            for line in password_file.read_text(encoding="utf-8").splitlines():
                if line.startswith("admin:"):
                    password = line.split(":", 1)[1]
                    break
    if not password:
        return WARN, "FREEAGENT_API_PASSWORD is empty and admin-password.txt was not found"
    body = json.dumps(
        {"username": _env("FREEAGENT_API_USER") or "admin", "password": password}
    ).encode("utf-8")
    request = urllib.request.Request(
        base.rstrip("/") + "/api/auth/login",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            response.read()
    except urllib.error.HTTPError as exc:
        return FAIL, f"login rejected with HTTP {exc.code}"
    return OK, "login accepted"


def _telegram() -> tuple[str, str]:
    token = _env("TELEGRAM_BOT_TOKEN")
    if not token:
        return WARN, "TELEGRAM_BOT_TOKEN is not set"
    from freeagent.telegram.client import TelegramClient

    me = TelegramClient(token).call("getMe")
    username = me.get("username") if isinstance(me, dict) else None
    return OK, f"connected as @{username}" if username else "token accepted"


def _allowlist() -> tuple[str, str]:
    raw = _env("FREEAGENT_TELEGRAM_ALLOWED_IDS")
    if not raw:
        if not _env("TELEGRAM_BOT_TOKEN"):
            return WARN, "not configured yet (set both TELEGRAM_BOT_TOKEN and the allowlist)"
        return FAIL, "FREEAGENT_TELEGRAM_ALLOWED_IDS is empty; the bot refuses to start"
    bad = [item for item in raw.replace(";", ",").split(",") if item.strip() and not item.strip().isdigit()]
    if bad:
        return FAIL, f"non-numeric entries: {', '.join(bad)}"
    return OK, f"{len([i for i in raw.replace(';', ',').split(',') if i.strip()])} allowed chat(s)"


def _selected_backend() -> str:
    requested = (_env("FREEAGENT_CLOUD_BACKEND") or "auto").lower()
    if requested in {"taskcloud", "e2b"}:
        return requested
    if _env("TASKCLOUD_API_KEY"):
        return "taskcloud"
    if _env("E2B_API_KEY"):
        return "e2b"
    return "taskcloud"


def _cloud_backend() -> tuple[str, str]:
    selected = _selected_backend()
    from freeagent.cloud.service import CloudServiceConfig

    config = CloudServiceConfig.from_env()
    state = OK if config.enabled else WARN
    return state, f"selected={selected}, enabled={config.enabled}"


def _taskcloud() -> tuple[str, str]:
    if _selected_backend() != "taskcloud":
        return WARN, "TaskCloud is not the selected backend"
    key = _env("TASKCLOUD_API_KEY")
    if not key:
        return WARN, "TASKCLOUD_API_KEY is not set; cloud tools are disabled"
    from freeagent.cloud.client import TaskCloudClient

    limits = TaskCloudClient(key).limits()
    plan = limits.get("plan")
    remaining = limits.get("free_hours_remaining")
    can_create = limits.get("can_create")
    detail = f"plan={plan}, free_hours_remaining={remaining}, can_create={can_create}"
    allow_paid = _env("TASKCLOUD_ALLOW_PAID").lower() in {"1", "true", "yes", "on"}
    if plan not in {None, "free"} and not allow_paid:
        return FAIL, detail + " (paid plan is refused; unset or use a free account)"
    return OK, detail


def _e2b() -> tuple[str, str]:
    if _selected_backend() != "e2b":
        return WARN, "E2B is not the selected backend"
    key = _env("E2B_API_KEY")
    if not key:
        return FAIL, "E2B is selected but E2B_API_KEY is empty"
    from freeagent.cloud.backends import E2BBackend
    from freeagent.cloud.errors import CloudError

    try:
        account = E2BBackend(key).account()
    except CloudError as exc:
        return FAIL, str(exc)
    return OK, str(account.get("note") or "E2B API key accepted")


def _deps() -> tuple[str, str]:
    import fastapi
    import uvicorn

    import freeagent.cloud
    import freeagent.server.api_cloud
    import freeagent.telegram

    return OK, f"fastapi={fastapi.__version__}, uvicorn={uvicorn.__version__}"


def main() -> int:
    print("Free-Ares preflight: Telegram + cloud computer (read-only, no secrets printed)\n")
    if sys.version_info < (3, 12):
        report("python", FAIL, f"{sys.version.split()[0]} (need 3.12+)")
    else:
        report("python", OK, sys.version.split()[0])

    check("dependencies", _deps)
    check("web API", _health)
    check("web login", _login)
    check("telegram token", _telegram)
    check("telegram allowlist", _allowlist)
    check("cloud backend", _cloud_backend)
    check("taskcloud key", _taskcloud)
    check("e2b key", _e2b)

    failed = [item for item in _results if item[1] == FAIL]
    warned = [item for item in _results if item[1] == WARN]
    print(f"\n{len(_results) - len(failed) - len(warned)} ok, {len(warned)} warning(s), {len(failed)} failure(s)")
    if failed:
        print("Fix the failures above before starting the bot.")
        return 1
    if warned:
        print("Warnings mean an optional integration is not configured yet.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
