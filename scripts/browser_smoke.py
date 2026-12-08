#!/usr/bin/env python3
"""Live smoke test for the sandbox browser.

Creates a throwaway E2B sandbox, installs Playwright and Chromium there, drives
public pages, checks the blocked addresses and the state round trip, then
deletes the sandbox. It makes no model requests and touches no user project.

    E2B_API_KEY=... python scripts/browser_smoke.py
    E2B_API_KEY=... python scripts/browser_smoke.py --keep   # debug

Exit code 0 means every check passed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from freeagent.browser import BrowserBlocked, BrowserSession, BrowserTools  # noqa: E402
from freeagent.cloud.service import CloudService, CloudServiceConfig  # noqa: E402
from freeagent.safefs import SafeRoot  # noqa: E402
from freeagent.server.security import safe_join  # noqa: E402

BLOCKED = (
    "http://127.0.0.1:8765/",
    "http://localhost/",
    "http://169.254.169.254/latest/meta-data/",
    "http://metadata.google.internal/computeMetadata/v1/",
    "http://10.0.0.1/",
    "http://[::1]/",
    "file:///etc/passwd",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="keep the sandbox for debugging")
    parser.add_argument("--workspace", default="", help="data directory (default: a temp dir)")
    args = parser.parse_args()

    if not os.getenv("E2B_API_KEY"):
        print("E2B_API_KEY is not set", file=sys.stderr)
        return 2
    os.environ.setdefault("FREEAGENT_CLOUD_BACKEND", "e2b")

    workspace = Path(args.workspace or tempfile.mkdtemp(prefix="freeagent-browser-"))
    service = CloudService(workspace / "data", config=CloudServiceConfig.from_env())
    computer = service.for_project("browser-smoke", workspace / "project")
    session = BrowserSession(computer)
    report: dict[str, Any] = {}
    failures: list[str] = []

    def check(name: str, call: Callable[[], Any]) -> None:
        started = time.time()
        try:
            report[name] = {"ok": True, "value": call(), "seconds": round(time.time() - started, 2)}
        except Exception as exc:  # noqa: BLE001 - the report needs every failure
            report[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            failures.append(name)

    try:
        started = time.time()
        session.ensure()
        report["install"] = {"ok": True, "seconds": round(time.time() - started, 1)}

        check("open", lambda: _open(session, "https://example.com/"))
        check("read", lambda: _read(session))
        check("screenshot", lambda: _screenshot(session))
        check("follow", lambda: _follow(session))
        check("tabs", lambda: _tabs(session))
        check("state", lambda: _state(session, computer))
        check("download", lambda: _download(session, computer, workspace))
        check("blocked", lambda: _blocked(session))
        check("secrets", lambda: _secrets(session, computer))
    finally:
        try:
            session.stop()
        except Exception:
            pass
        if not args.keep:
            try:
                computer.delete()
                report["cleanup"] = {"ok": True, "sandbox_deleted": True}
            except Exception as exc:  # noqa: BLE001
                report["cleanup"] = {"ok": False, "error": str(exc)}
        else:
            report["cleanup"] = {"ok": True, "kept": computer.status().get("sandbox_id")}

    report["sandbox"] = computer.status().get("sandbox_id")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if failures:
        print(f"FAILED: {', '.join(failures)}", file=sys.stderr)
        return 1
    print("browser smoke: all checks passed")
    return 0


def _open(session: BrowserSession, url: str) -> dict[str, Any]:
    reply = session.call("open", url=url)
    assert reply["title"] == "Example Domain", reply
    assert reply.get("status") == 200, reply
    return {"title": reply["title"], "url": reply["url"], "status": reply.get("status")}


def _read(session: BrowserSession) -> dict[str, Any]:
    reply = session.call("read", max_chars=2000)
    text = reply["text"]
    assert "Example Domain" in reply["title"], reply["title"]
    assert len(text) > 40, text[:200]
    return {"title": reply["title"], "chars": len(text)}


def _screenshot(session: BrowserSession) -> dict[str, Any]:
    reply = session.call("screenshot", full_page=True)
    data = session.screenshot_bytes(reply["path"])
    assert data.startswith(b"\x89PNG\r\n\x1a\n"), data[:8]
    assert len(data) > 1000, len(data)
    return {"bytes": len(data), "path": reply["path"]}


def _follow(session: BrowserSession) -> dict[str, Any]:
    # httpbin serves a deterministic page of links; example.com no longer has one.
    session.call("open", url="https://httpbin.org/links/5/0")
    reply = session.call("click", href="/links/5/1")
    assert reply["url"].rstrip("/").endswith("/links/5/1"), reply
    return {"url": reply["url"]}


def _tabs(session: BrowserSession) -> dict[str, Any]:
    session.call("tabs", op="new")
    opened = session.call("open", url="https://httpbin.org/forms/post")
    listing = session.call("tabs", op="list")
    assert len(listing["tabs"]) == 2, listing
    assert listing["current"] == 1, listing
    filled = session.call("fill", selector='input[name="custname"]', value="Free-Ares")
    assert filled["filled"] == 'input[name="custname"]', filled
    session.call("tabs", op="switch", index=0)
    first = session.call("read", max_chars=200)
    assert first["tab"] == 0, first
    session.call("tabs", op="close")
    remaining = session.call("tabs", op="list")
    assert len(remaining["tabs"]) == 1, remaining
    return {"opened": opened["title"], "tabs_after_close": len(remaining["tabs"])}


def _state(session: BrowserSession, computer: Any) -> dict[str, Any]:
    session.call("open", url="https://httpbin.org/cookies/set?freeagent=smoke")
    saved = session.save_state()
    data = session.export_state()
    payload = json.loads(data)
    names = [cookie.get("name") for cookie in payload.get("cookies") or []]
    assert "freeagent" in names, names
    # Restart the daemon: it must reload the state file by itself.
    session.stop()
    session.ensure()
    reloaded = session.import_state(data)
    assert reloaded["op"] == "load", reloaded
    session.call("open", url="https://httpbin.org/cookies")
    text = session.call("read", max_chars=2000)["text"]
    assert "smoke" in text, text[:300]
    return {"cookies": saved["cookies"], "origins": saved["origins"], "restored": True}


def _download(session: BrowserSession, computer: Any, workspace: Path) -> dict[str, Any]:
    project = Path(workspace) / "project"
    tools = BrowserTools(session, project)
    reply = tools.dispatch(
        "browser_download", {"url": "https://example.com/", "filename": "example.html"}
    )
    assert not reply.startswith(("ERROR", "BLOCKED")), reply
    meta = json.loads(reply)
    assert meta["size"] > 0, meta
    assert meta["content_type"].startswith("text/html"), meta
    assert meta["downloaded_at"].endswith("Z"), meta

    # The file API resolves and reads it exactly like this.
    target = safe_join(project, meta["path"], must_exist=True)
    with SafeRoot(project) as files:
        body = files.read_bytes(meta["path"])
        listing = [entry.path for entry in files.list_dir("downloads")]
    assert b"Example Domain" in body, body[:200]
    assert meta["filename"] in listing, listing

    refused = tools.dispatch("browser_download", {"url": "http://169.254.169.254/latest/meta-data/"})
    assert refused.startswith("BLOCKED"), refused

    # Redirects are followed one hop at a time, so the policy sees each target.
    redirect = tools.dispatch(
        "browser_download",
        {"url": "https://httpbin.org/redirect/2", "filename": "redirected.json"},
    )
    assert not redirect.startswith(("ERROR", "BLOCKED")), redirect
    followed = json.loads(redirect)
    assert len(followed["redirects"]) >= 2, followed
    assert followed["content_type"].startswith("application/json"), followed
    leftover = computer.exec("ls -A /home/user/.freeagent-browser/downloads", timeout_seconds=30)
    assert not (leftover.stdout or "").strip(), leftover.stdout

    return {
        "path": meta["path"],
        "size": meta["size"],
        "content_type": meta["content_type"],
        "url": meta["url"],
        "visible_through_file_api": target.is_file(),
        "ssrf_blocked": True,
        "redirect_hops": followed["redirects"],
        "sandbox_copy_removed": True,
    }


def _blocked(session: BrowserSession) -> dict[str, Any]:
    blocked = {}
    for url in BLOCKED:
        try:
            session.call("open", url=url)
        except BrowserBlocked as exc:
            blocked[url] = exc.reason
        else:
            raise AssertionError(f"{url} was not blocked")
    return blocked


def _secrets(session: BrowserSession, computer: Any) -> dict[str, Any]:
    pid = session.call("health").get("pid")
    assert pid, "the daemon did not report a pid"
    script = (
        f"test -r /proc/{pid}/environ || {{ echo 'no environ'; exit 1; }}; "
        f"tr '\\0' '\\n' < /proc/{pid}/environ | sed 's/=.*//' | sort | tr '\\n' ',' ; echo; "
        f"tr '\\0' '\\n' < /proc/{pid}/environ | grep -c 'E2B_API_KEY' || true"
    )
    result = computer.exec(script, timeout_seconds=60)
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    names = lines[0] if lines else ""
    hits = int(lines[1]) if len(lines) > 1 and lines[1].isdigit() else 0
    assert "E2B_API_KEY" not in names, names
    assert hits == 0, lines
    assert "HOME" in names and "PATH" in names, names
    return {"daemon_env_names": names, "e2b_key_present": False}


if __name__ == "__main__":
    sys.exit(main())
