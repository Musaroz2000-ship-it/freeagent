"""The server-side driver for the sandbox browser.

A fake computer emulates the handful of shell commands the session uses, so the
install sequence, the request encoding, the secret hygiene and the state
transfer are all exercised without a sandbox.
"""

from __future__ import annotations

import base64
import json
import os
import re
import types

import pytest

from freeagent.browser import BrowserError, BrowserSession, BrowserUnavailable
from freeagent.browser.policy import BrowserBlocked
from freeagent.cloud.client import ExecResult

DIR = "/home/user/.freeagent-browser"


class FakeComputer:
    def __init__(self, provider: str = "e2b") -> None:
        self.backend = types.SimpleNamespace(name=provider)
        self.commands: list[str] = []
        self.files: dict[str, bytes] = {}
        self.pending: dict[str, bytes] = {}
        self.daemon_ready = False
        self.requests: list[dict] = []
        self.background: list[str] = []
        self.fail_install = False

    def exec(self, command: str, *, cwd=None, timeout_seconds: int = 300, background: bool = False) -> ExecResult:
        self.commands.append(command)
        stdout, code, stderr = self._handle(command)
        return ExecResult(command_id="c1", exit_code=code, stdout=stdout, stderr=stderr, duration_ms=1)

    # -- the tiny shell ---------------------------------------------------

    def _handle(self, command: str) -> tuple[str, int, str]:
        if match := re.match(r"test -f (\S+) && echo ready$", command):
            return ("ready\n", 0, "") if match.group(1) in self.files else ("", 1, "")
        if command.startswith("mkdir -p ") or command.startswith("touch ") or command.startswith("chmod "):
            if command.startswith("touch "):
                self.files.setdefault(command.split(" ", 1)[1], b"")
            return ("", 0, "")
        if match := re.match(r"rm -f (\S+)$", command):
            self.files.pop(match.group(1), None)
            self.pending.pop(match.group(1), None)
            return ("", 0, "")
        if match := re.match(r"rm -rf (\S+)$", command):
            for path in [p for p in self.files if p.startswith(match.group(1))]:
                del self.files[path]
            return ("", 0, "")
        if match := re.match(r"printf '%s' (\S+) >> (\S+)$", command):
            self.pending[match.group(2)] = self.pending.get(match.group(2), b"") + match.group(1).encode()
            return ("", 0, "")
        if match := re.match(r"base64 -d (\S+) > (\S+) && rm -f (\S+)$", command):
            self.files[match.group(2)] = base64.b64decode(self.pending.pop(match.group(1), b""))
            return ("", 0, "")
        if match := re.match(r"base64 -w0 (\S+)$", command):
            data = self.files.get(match.group(1))
            if data is None:
                return ("", 1, "no such file")
            return (base64.b64encode(data).decode(), 0, "")
        if command.startswith("python3 -m pip install"):
            if self.fail_install:
                return ("", 1, "ERROR: no matching distribution found")
            return ("", 0, "")
        if command.startswith("sudo -n python3 -m playwright install-deps"):
            return ("", 0, "")
        if command.startswith("python3 -m playwright install"):
            return ("", 0, "")
        if "daemon.py serve" in command:
            self.daemon_ready = True
            self.background.append(command)
            return ("", 0, "")
        if match := re.search(r"daemon\.py client --port (\d+) --b64 (\S+) --timeout (\d+)", command):
            request = json.loads(base64.b64decode(match.group(2)))
            self.requests.append(request)
            return (json.dumps(self._reply(request)) + "\n", 0, "")
        if command.startswith("tail -n"):
            return ("Traceback: boom\n", 0, "")
        raise AssertionError(f"unexpected command: {command[:120]}")

    def read_bytes(self, path: str, *, max_bytes: int = 8 * 1024 * 1024) -> bytes:
        data = self.files.get(path)
        if data is None:
            raise FileNotFoundError(path)
        if len(data) > max_bytes:
            raise ValueError(f"{path} is larger than {max_bytes} bytes")
        return data

    def _reply(self, request: dict) -> dict:
        action = request.get("action")
        if action == "download":
            return {
                "ok": True,
                "path": f"{DIR}/downloads/tok/report.pdf",
                "filename": "report.pdf",
                "size": 5,
                "content_type": "application/pdf",
                "url": "https://example.com/report.pdf",
                "requested_url": request.get("url"),
                "redirects": [],
                "sha256": "0" * 64,
            }
        if action == "health":
            return {"ok": True, "running": True, "tabs": 1, "current": 0} if self.daemon_ready else {"ok": False}
        if action == "open":
            return {"ok": True, "url": request["url"], "title": "Example", "tab": 0, "tabs": 1}
        if action == "state":
            return {"ok": True, "op": request.get("op"), "path": f"{DIR}/state.json", "cookies": 0, "origins": 0}
        if action == "missing":
            return {"ok": False, "error": "not_found", "message": "no element matches"}
        return {"ok": True, "action": action}


@pytest.fixture()
def computer() -> FakeComputer:
    return FakeComputer()


@pytest.fixture()
def session(computer: FakeComputer) -> BrowserSession:
    return BrowserSession(computer)


def test_ensure_installs_playwright_once_and_starts_the_daemon(session: BrowserSession, computer: FakeComputer) -> None:
    session.ensure()
    session.ensure()

    installs = [c for c in computer.commands if c.startswith("python3 -m pip install")]
    assert len(installs) == 1
    assert any("playwright install chromium" in c for c in computer.commands)
    assert any("daemon.py serve" in c for c in computer.background)
    assert f"{DIR}/daemon.py" in computer.files
    assert f"{DIR}/policy.py" in computer.files
    assert computer.daemon_ready is True


def test_open_sends_one_base64_request(session: BrowserSession, computer: FakeComputer) -> None:
    reply = session.call("open", url="https://example.com/")

    assert reply["ok"] is True
    assert computer.requests[-1] == {"action": "open", "url": "https://example.com/"}


def test_blocked_url_never_reaches_the_sandbox(session: BrowserSession, computer: FakeComputer) -> None:
    with pytest.raises(BrowserBlocked):
        session.call("open", url="http://169.254.169.254/latest/meta-data/")

    assert computer.requests == []
    assert computer.commands == []


def test_other_backends_are_refused() -> None:
    session = BrowserSession(FakeComputer(provider="taskcloud"))
    with pytest.raises(BrowserUnavailable):
        session.ensure()


def test_install_failure_is_reported(computer: FakeComputer) -> None:
    computer.fail_install = True
    with pytest.raises(BrowserUnavailable, match="pip install playwright failed"):
        BrowserSession(computer).ensure()


def test_daemon_errors_become_browser_errors(session: BrowserSession) -> None:
    with pytest.raises(BrowserError) as excinfo:
        session.call("missing")
    assert excinfo.value.code == "not_found"


def test_no_server_secret_reaches_the_sandbox(session: BrowserSession, computer: FakeComputer, monkeypatch) -> None:
    secret = "e2b-secret-value-123"
    monkeypatch.setenv("E2B_API_KEY", secret)

    session.ensure()
    session.call("open", url="https://example.com/")

    transcript = "\n".join(computer.commands)
    assert secret not in transcript
    assert "env -i" in transcript
    assert os.environ["E2B_API_KEY"] not in json.dumps(computer.requests)


def test_state_is_transferred_both_ways(session: BrowserSession, computer: FakeComputer) -> None:
    session.ensure()
    payload = b'{"cookies": [], "origins": []}'

    reply = session.import_state(payload)
    assert reply["op"] == "load"
    assert computer.files[f"{DIR}/state.json"] == payload
    assert any(c.startswith(f"chmod 600 {DIR}/state.json") for c in computer.commands)

    assert session.export_state() == payload


def test_screenshot_bytes_are_fetched(session: BrowserSession, computer: FakeComputer) -> None:
    session.ensure()
    computer.files[f"{DIR}/shot.png"] = b"\x89PNG\r\n\x1a\n"

    assert session.screenshot_bytes(f"{DIR}/shot.png") == b"\x89PNG\r\n\x1a\n"


def test_stop_never_raises_when_the_daemon_is_gone(session: BrowserSession, computer: FakeComputer) -> None:
    computer.daemon_ready = False
    session.stop()  # must not raise even though nothing answers


def test_download_pulls_bytes_and_removes_the_sandbox_copy(
    session: BrowserSession, computer: FakeComputer
) -> None:
    computer.files[f"{DIR}/downloads/tok/report.pdf"] = b"%PDF-"

    result = session.download(url="https://example.com/report.pdf")

    assert result["data"] == b"%PDF-"
    assert result["filename"] == "report.pdf"
    assert result["content_type"] == "application/pdf"
    assert computer.requests[-1] == {
        "action": "download",
        "url": "https://example.com/report.pdf",
        "selector": None,
        "text": None,
        "timeout_ms": 60_000,
        "max_bytes": 5 * 1024 * 1024,
    }
    assert any(command.startswith("rm -rf ") for command in computer.commands)
    assert f"{DIR}/downloads/tok/report.pdf" not in computer.files


def test_download_refuses_a_blocked_url_before_touching_the_sandbox(
    session: BrowserSession, computer: FakeComputer
) -> None:
    with pytest.raises(BrowserBlocked):
        session.download(url="http://169.254.169.254/latest/meta-data/")

    assert computer.commands == []
    assert computer.requests == []


def test_download_needs_a_target(session: BrowserSession) -> None:
    with pytest.raises(BrowserError) as caught:
        session.download()
    assert caught.value.code == "bad_request"


def test_download_rejects_an_oversized_file(session: BrowserSession, computer: FakeComputer) -> None:
    computer.files[f"{DIR}/downloads/tok/report.pdf"] = b"x" * 4096

    with pytest.raises(BrowserError) as caught:
        session.download(url="https://example.com/report.pdf", max_bytes=2048)

    assert caught.value.code == "too_large"


def test_download_limits_concurrency(session: BrowserSession) -> None:
    session._download_slots.acquire()
    session._download_slots.acquire()
    try:
        with pytest.raises(BrowserError) as caught:
            session.download(url="https://example.com/report.pdf")
        assert caught.value.code == "busy"
    finally:
        session._download_slots.release()
        session._download_slots.release()


def test_download_reports_daemon_failures(session: BrowserSession, computer: FakeComputer) -> None:
    def broken(request: dict) -> dict:
        if request.get("action") == "health":
            return {"ok": True, "running": True, "tabs": 1, "current": 0}
        return {"ok": False, "error": "http_status", "message": "404 from https://example.com/x"}

    computer._reply = broken  # type: ignore[method-assign]

    with pytest.raises(BrowserError) as caught:
        session.download(url="https://example.com/x")

    assert caught.value.code == "http_status"
    assert "404" in caught.value.message


def test_download_clamps_the_timeout(session: BrowserSession, computer: FakeComputer) -> None:
    computer.files[f"{DIR}/downloads/tok/report.pdf"] = b"%PDF-"

    session.download(url="https://example.com/report.pdf", timeout=10**6)

    assert computer.requests[-1]["timeout_ms"] == 120_000


def test_download_refuses_a_path_outside_the_download_directory(
    session: BrowserSession, computer: FakeComputer
) -> None:
    def escaped(request: dict) -> dict:
        if request.get("action") == "health":
            return {"ok": True, "running": True, "tabs": 1, "current": 0}
        return {"ok": True, "path": "/home/user/.ssh/id_rsa", "size": 1}

    computer._reply = escaped  # type: ignore[method-assign]

    with pytest.raises(BrowserError) as caught:
        session.download(url="https://example.com/x")

    assert caught.value.code == "download_failed"
    assert computer.files == {}
