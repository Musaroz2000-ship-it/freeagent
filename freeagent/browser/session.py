"""Drive the sandbox browser from the Free-Ares server.

The browser lives inside the E2B sandbox: Chromium, Playwright, the page state
and the screenshots never leave it. This module only ships the daemon (once per
sandbox), starts it, and posts one JSON action per call.

Two boundaries are enforced here as well as in the daemon:

* every URL is checked by :class:`freeagent.browser.policy.UrlPolicy` before it
  is sent anywhere;
* the daemon starts with a scrubbed environment (``env -i``), so the sandbox's
  provider credentials — and the server's own secrets, which are never sent —
  cannot reach the browser process.
"""

from __future__ import annotations

import base64
import json
import posixpath
import shlex
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .policy import BrowserBlocked, UrlPolicy

REMOTE_DIR = "/home/user/.freeagent-browser"
DEFAULT_PORT = 8765
INSTALL_TIMEOUT = 900
ACTION_TIMEOUT = 120
MAX_TRANSFER_BYTES = 8 * 1024 * 1024
WRITE_CHUNK = 40_000
MAX_DOWNLOAD_BYTES = 5 * 1024 * 1024
MAX_DOWNLOAD_SECONDS = 120
MAX_CONCURRENT_DOWNLOADS = 2


class BrowserUnavailable(RuntimeError):
    """The browser cannot run for this project (no E2B sandbox, install failed)."""


class BrowserError(RuntimeError):
    """The daemon answered with an error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


def _source(name: str) -> str:
    return Path(__file__).with_name(name).read_text(encoding="utf-8")


class BrowserSession:
    """One project's browser inside its E2B sandbox."""

    def __init__(
        self,
        computer: Any,
        *,
        port: int = DEFAULT_PORT,
        policy: UrlPolicy | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.computer = computer
        self.port = int(port)
        self.policy = policy or UrlPolicy()
        self.on_event = on_event
        self._log_path = f"{REMOTE_DIR}/daemon.log"
        self._download_slots = threading.BoundedSemaphore(MAX_CONCURRENT_DOWNLOADS)

    # -- transport --------------------------------------------------------

    @property
    def provider(self) -> str:
        return str(getattr(self.computer.backend, "name", "") or "")

    def _emit(self, kind: str, **payload: Any) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event({"kind": kind, **payload})
        except Exception:
            pass

    def _run(self, command: str, *, timeout: int = 60) -> Any:
        return self.computer.exec(command, timeout_seconds=timeout)

    def _write_remote(self, path: str, data: bytes) -> None:
        encoded = base64.b64encode(data).decode("ascii")
        temp = f"{path}.b64"
        self._run(f"rm -f {shlex.quote(temp)}", timeout=30)
        for start in range(0, len(encoded), WRITE_CHUNK):
            chunk = encoded[start : start + WRITE_CHUNK]
            self._run(f"printf '%s' {shlex.quote(chunk)} >> {shlex.quote(temp)}", timeout=60)
        result = self._run(
            f"base64 -d {shlex.quote(temp)} > {shlex.quote(path)} && rm -f {shlex.quote(temp)}",
            timeout=60,
        )
        if result.exit_code not in (0, None):
            raise BrowserUnavailable(f"could not write {path}: {(result.stderr or '').strip()[:200]}")

    def _read_remote(self, path: str, *, limit: int = MAX_TRANSFER_BYTES) -> bytes:
        result = self._run(f"base64 -w0 {shlex.quote(path)}", timeout=120)
        if result.exit_code not in (0, None):
            raise BrowserUnavailable(f"could not read {path}: {(result.stderr or '').strip()[:200]}")
        data = base64.b64decode(result.stdout.strip() or b"")
        if len(data) > limit:
            raise BrowserUnavailable(f"{path} is larger than {limit} bytes")
        return data

    # -- lifecycle --------------------------------------------------------

    def _require_e2b(self) -> None:
        if self.provider != "e2b":
            raise BrowserUnavailable(
                "the browser needs the E2B backend; the current provider is "
                f"{self.provider or 'unknown'}"
            )

    def _client(self, request: dict[str, Any], *, timeout: float = ACTION_TIMEOUT) -> dict[str, Any]:
        payload = base64.b64encode(json.dumps(request).encode("utf-8")).decode("ascii")
        command = (
            f"cd {REMOTE_DIR} && python3 daemon.py client --port {self.port} "
            f"--b64 {payload} --timeout {int(timeout)}"
        )
        result = self._run(command, timeout=int(timeout) + 20)
        lines = [line for line in (result.stdout or "").splitlines() if line.strip()]
        if not lines:
            raise BrowserError("daemon_unreachable", (result.stderr or "").strip()[:300])
        try:
            reply = json.loads(lines[-1])
        except json.JSONDecodeError:
            raise BrowserError("daemon_protocol", lines[-1][:300]) from None
        if not isinstance(reply, dict):
            raise BrowserError("daemon_protocol", "reply is not an object")
        return reply

    def _healthy(self) -> bool:
        try:
            reply = self._client({"action": "health"}, timeout=15)
        except (BrowserError, BrowserUnavailable):
            return False
        return bool(reply.get("ok"))

    def _prepare(self) -> None:
        marker = f"{REMOTE_DIR}/.installed"
        check = self._run(f"test -f {marker} && echo ready", timeout=30)
        if "ready" in (check.stdout or ""):
            return
        self._emit("browser_install", step="upload")
        self._run(f"mkdir -p {REMOTE_DIR}", timeout=30)
        self._write_remote(f"{REMOTE_DIR}/policy.py", _source("policy.py").encode("utf-8"))
        self._write_remote(f"{REMOTE_DIR}/daemon.py", _source("daemon.py").encode("utf-8"))

        self._emit("browser_install", step="playwright")
        install = self._run(
            "python3 -m pip install --quiet --disable-pip-version-check playwright "
            "|| python3 -m pip install --quiet --break-system-packages "
            "--disable-pip-version-check playwright",
            timeout=INSTALL_TIMEOUT,
        )
        if install.exit_code not in (0, None):
            raise BrowserUnavailable(f"pip install playwright failed: {(install.stderr or '').strip()[:300]}")

        # Chromium needs system libraries. E2B sandboxes give the user passwordless
        # sudo; without it the install is best-effort and the launch error is
        # reported by ensure() with the daemon log.
        self._emit("browser_install", step="deps")
        deps = self._run("sudo -n python3 -m playwright install-deps chromium", timeout=INSTALL_TIMEOUT)
        if deps.exit_code not in (0, None):
            self._emit("browser_install", step="deps_failed", exit_code=deps.exit_code)

        self._emit("browser_install", step="chromium")
        chromium = self._run("python3 -m playwright install chromium", timeout=INSTALL_TIMEOUT)
        if chromium.exit_code not in (0, None):
            raise BrowserUnavailable(
                f"playwright install chromium failed: {(chromium.stderr or '').strip()[:300]}"
            )
        self._run(f"touch {marker}", timeout=30)

    def _start(self) -> None:
        self._emit("browser_start", port=self.port)
        command = (
            f"cd {REMOTE_DIR} && exec env -i HOME=/home/user PATH=/usr/local/bin:/usr/bin:/bin "
            f"python3 daemon.py serve --port {self.port} --state {REMOTE_DIR}/state.json"
        )
        result = self.computer.exec(command, timeout_seconds=30, background=True)
        self._log_path = str((result.raw or {}).get("log_path") or f"{REMOTE_DIR}/daemon.log")

    def ensure(self) -> None:
        """Start the browser if it is not already answering."""
        self._require_e2b()
        if self._healthy():
            return
        self._prepare()
        self._start()
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self._healthy():
                return
            time.sleep(1)
        log = self._run(f"tail -n 20 {self._log_path}", timeout=30)
        detail = (log.stdout or log.stderr or "").strip()[-500:]
        raise BrowserUnavailable(f"browser daemon did not start: {detail}")

    def call(self, action: str, **params: Any) -> dict[str, Any]:
        """Run one action; raises :class:`BrowserBlocked` or :class:`BrowserError`."""
        if action == "open":
            self.policy.check_or_raise(str(params.get("url") or ""))
        self.ensure()
        timeout = float(params.pop("client_timeout", ACTION_TIMEOUT))
        request = {"action": action, **params}
        self._emit(f"browser_{action}", **{k: v for k, v in params.items() if k in {"url", "op", "selector"}})
        reply = self._client(request, timeout=timeout)
        if not reply.get("ok"):
            code = str(reply.get("error") or "browser")
            message = str(reply.get("message") or "")
            if code == "blocked":
                raise BrowserBlocked(message)
            raise BrowserError(code, message)
        return reply

    def download(
        self,
        *,
        url: str | None = None,
        selector: str | None = None,
        text: str | None = None,
        timeout: float = 60.0,
        max_bytes: int = MAX_DOWNLOAD_BYTES,
    ) -> dict[str, Any]:
        """Download into the sandbox and return ``{"data": bytes, ...metadata}``.

        The file is read back through the E2B files API and the sandbox copy is
        removed immediately; the caller decides where (and whether) to keep it.
        """
        if url:
            self.policy.check_or_raise(str(url))
        elif not (selector or text):
            raise BrowserError("bad_request", "download needs a url, selector or text")
        limit = max(1024, min(int(max_bytes), MAX_DOWNLOAD_BYTES))
        wait = max(1.0, min(float(timeout), MAX_DOWNLOAD_SECONDS))
        if not self._download_slots.acquire(blocking=False):
            raise BrowserError("busy", f"at most {MAX_CONCURRENT_DOWNLOADS} downloads at a time")
        try:
            self.ensure()
            self._emit("browser_download", target=str(url or selector or text)[:300])
            reply = self._client(
                {
                    "action": "download",
                    "url": url,
                    "selector": selector,
                    "text": text,
                    "timeout_ms": int(wait * 1000),
                    "max_bytes": limit,
                },
                timeout=wait + 30,
            )
            if not reply.get("ok"):
                code = str(reply.get("error") or "browser")
                message = str(reply.get("message") or "")
                if code == "blocked":
                    raise BrowserBlocked(message)
                raise BrowserError(code, message)
            remote = str(reply.get("path") or "")
            if not remote.startswith(f"{REMOTE_DIR}/downloads/"):
                raise BrowserError("download_failed", f"unexpected path {remote!r}")
            try:
                data = self.computer.read_bytes(remote, max_bytes=limit)
            except ValueError as exc:
                raise BrowserError("too_large", str(exc)) from None
            finally:
                try:
                    self._run(f"rm -rf {shlex.quote(posixpath.dirname(remote))}", timeout=30)
                except Exception:  # cleanup must not hide the real failure
                    pass
            if len(data) > limit:
                raise BrowserError("too_large", f"{len(data)} bytes, limit {limit}")
            return {**reply, "size": len(data), "data": data}
        finally:
            self._download_slots.release()

    def stop(self) -> None:
        try:
            self._client({"action": "close"}, timeout=30)
        except Exception:
            pass

    # -- state and screenshots -------------------------------------------

    def save_state(self) -> dict[str, Any]:
        return self.call("state", op="save")

    def export_state(self) -> bytes:
        return self._read_remote(f"{REMOTE_DIR}/state.json")

    def import_state(self, data: bytes) -> dict[str, Any]:
        self._write_remote(f"{REMOTE_DIR}/state.json", data)
        self._run(f"chmod 600 {REMOTE_DIR}/state.json", timeout=30)
        return self.call("state", op="load")

    def reset_state(self) -> dict[str, Any]:
        return self.call("state", op="reset")

    def screenshot_bytes(self, remote_path: str) -> bytes:
        return self._read_remote(remote_path)
