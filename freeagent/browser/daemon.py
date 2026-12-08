"""Browser daemon that runs inside the cloud sandbox.

Two entry points::

    python3 daemon.py serve  --port 8765 --state state.json
    python3 daemon.py client --port 8765 --b64 <base64 json>

``serve`` owns one Chromium instance and a JSON endpoint on ``127.0.0.1``.
``client`` posts one action and prints the JSON reply. The Free-Ares server
drives the browser through ``client``, so the browser never leaves the sandbox
and no port is ever exposed to the internet.

Playwright is imported only when ``serve`` starts, so the module can be
imported by the Free-Ares tests without a browser installed.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

try:  # imported as part of the package in tests
    from .policy import BrowserBlocked, UrlPolicy
except ImportError:  # executed as a script inside the sandbox
    from policy import BrowserBlocked, UrlPolicy  # type: ignore[no-redef]

PROTOCOL = 1
MAX_TEXT_CHARS = 200_000
MAX_TABS = 8
DEFAULT_TIMEOUT_MS = 20_000


class BrowserError(RuntimeError):
    """A failure the caller can act on, with a stable ``code``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class BrowserService:
    """Transport-independent request handling; the driver does the browser work."""

    def __init__(self, driver: Any, policy: UrlPolicy | None = None) -> None:
        self.driver = driver
        self.policy = policy or UrlPolicy()
        self.on_close: Any = None
        self._lock = threading.Lock()

    def handle(self, request: dict[str, Any]) -> dict[str, Any]:
        action = str(request.get("action") or "")
        try:
            with self._lock:
                return self._dispatch(action, request)
        except BrowserBlocked as exc:
            return {"ok": False, "error": "blocked", "message": exc.reason}
        except BrowserError as exc:
            return {"ok": False, "error": exc.code, "message": str(exc)}
        except Exception as exc:  # a page or browser failure must not kill the daemon
            return {"ok": False, "error": "browser", "message": f"{type(exc).__name__}: {exc}"}

    def _dispatch(self, action: str, request: dict[str, Any]) -> dict[str, Any]:
        if action == "health":
            return {"ok": True, "version": PROTOCOL, **self.driver.health()}
        if action == "open":
            url = self.policy.check_or_raise(str(request.get("url") or ""))
            return self.driver.open(
                url,
                new_tab=bool(request.get("new_tab")),
                timeout_ms=int(request.get("timeout_ms") or DEFAULT_TIMEOUT_MS),
            )
        if action == "read":
            return self.driver.read(max_chars=int(request.get("max_chars") or 8000))
        if action == "screenshot":
            return self.driver.screenshot(full_page=bool(request.get("full_page")))
        if action == "click":
            return self.driver.click(
                selector=request.get("selector"),
                text=request.get("text"),
                href=request.get("href"),
                timeout_ms=int(request.get("timeout_ms") or DEFAULT_TIMEOUT_MS),
            )
        if action == "fill":
            selector = str(request.get("selector") or "")
            if not selector:
                raise BrowserError("bad_request", "fill needs a selector")
            return self.driver.fill(
                selector,
                str(request.get("value") or ""),
                submit=bool(request.get("submit")),
                timeout_ms=int(request.get("timeout_ms") or DEFAULT_TIMEOUT_MS),
            )
        if action == "tabs":
            return self.driver.tabs(op=str(request.get("op") or "list"), index=request.get("index"))
        if action == "state":
            return self.driver.state(op=str(request.get("op") or "save"))
        if action == "close":
            result = self.driver.close()
            if self.on_close is not None:
                self.on_close()
            return result
        raise BrowserError("unknown_action", f"unknown action {action!r}")


class PlaywrightDriver:
    """One Chromium context, several tabs, a persisted storage state."""

    def __init__(
        self,
        state_path: str | Path = "state.json",
        *,
        policy: UrlPolicy | None = None,
        headless: bool = True,
    ) -> None:
        self.state_path = Path(state_path)
        self.policy = policy or UrlPolicy()
        self.headless = headless
        self._pw = None
        self._browser = None
        self._context = None
        self._current = 0
        self.blocked: list[dict[str, str]] = []

    # -- lifecycle --------------------------------------------------------

    def start(self) -> None:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=self.headless,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-background-networking",
                "--no-first-run",
                # A free E2B sandbox has about 470 MB of RAM. V8's JIT reserves a
                # code range the renderer cannot get there ("Failed to reserve
                # virtual memory for CodeRange"), so the renderer dies on the
                # first page. JIT-less JS costs speed and WebAssembly, not pages.
                "--js-flags=--jitless",
            ],
        )
        self._new_context()

    def _new_context(self) -> None:
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
        kwargs: dict[str, Any] = {
            "viewport": {"width": 1280, "height": 800},
            "locale": "en-US",
            "service_workers": "block",
        }
        if self.state_path.is_file():
            kwargs["storage_state"] = str(self.state_path)
        self._context = self._browser.new_context(**kwargs)
        self._context.route("**/*", self._guard)
        self._context.new_page()
        self._current = 0

    def close(self) -> dict[str, Any]:
        for target in (self._context, self._browser):
            if target is not None:
                try:
                    target.close()
                except Exception:
                    pass
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
        self._context = self._browser = self._pw = None
        return {"ok": True, "closed": True}

    # -- helpers ----------------------------------------------------------

    @property
    def pages(self) -> list[Any]:
        return list(self._context.pages) if self._context is not None else []

    @property
    def page(self) -> Any:
        pages = self.pages
        if not pages:
            if self._context is None:
                raise BrowserError("not_running", "browser is not running")
            self._context.new_page()
            pages = self.pages
        self._current = min(self._current, len(pages) - 1)
        return pages[self._current]

    def _guard(self, route: Any) -> None:
        try:
            url = route.request.url
        except Exception:
            route.continue_()
            return
        decision = self.policy.check(url)
        if decision.allowed:
            route.continue_()
            return
        self.blocked.append({"url": url[:300], "reason": decision.reason})
        del self.blocked[:-20]
        try:
            route.abort("blockedbyclient")
        except Exception:
            pass

    def _ensure_public(self, page: Any) -> None:
        """Refuse to stay on a page reached through a redirect to a private host."""
        decision = self.policy.check(page.url)
        if decision.allowed:
            return
        try:
            page.goto("about:blank")
        except Exception:
            pass
        raise BrowserBlocked(decision.reason, page.url)

    @staticmethod
    def _title(page: Any) -> str:
        try:
            return page.title()
        except Exception:
            return ""

    def _summary(self, page: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "url": page.url,
            "title": self._title(page),
            "tab": self._current,
            "tabs": len(self.pages),
        }

    # -- actions ----------------------------------------------------------

    def health(self) -> dict[str, Any]:
        return {
            "running": self._context is not None,
            "tabs": len(self.pages),
            "current": self._current,
            "pid": os.getpid(),
        }

    def open(self, url: str, *, new_tab: bool = False, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> dict[str, Any]:
        if new_tab and len(self.pages) >= MAX_TABS:
            raise BrowserError("too_many_tabs", f"at most {MAX_TABS} tabs are allowed")
        if new_tab:
            self._context.new_page()
            self._current = len(self.pages) - 1
        page = self.page
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        except Exception as exc:
            if "Timeout" in type(exc).__name__ or "timeout" in str(exc).lower():
                raise BrowserError("timeout", f"page did not load within {timeout_ms} ms") from None
            raise BrowserError("navigation_failed", str(exc).splitlines()[0]) from None
        self._ensure_public(page)
        result = self._summary(page)
        result["status"] = getattr(response, "status", None)
        return result

    def read(self, *, max_chars: int = 8000) -> dict[str, Any]:
        page = self.page
        limit = max(200, min(int(max_chars), MAX_TEXT_CHARS))
        try:
            text = page.inner_text("body")
        except Exception:
            text = ""
        text = " ".join(text.split()) if len(text) < 2 else text
        return {
            "ok": True,
            "url": page.url,
            "title": self._title(page),
            "text": text[:limit],
            "truncated": len(text) > limit,
            "tab": self._current,
            "tabs": len(self.pages),
        }

    def screenshot(self, *, full_page: bool = False) -> dict[str, Any]:
        page = self.page
        target = self.state_path.parent / f"screenshot-{int(time.time() * 1000)}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(target), full_page=full_page, timeout=DEFAULT_TIMEOUT_MS)
        return {
            "ok": True,
            "path": str(target),
            "bytes": target.stat().st_size,
            "url": page.url,
            "title": self._title(page),
        }

    def click(
        self,
        *,
        selector: str | None = None,
        text: str | None = None,
        href: str | None = None,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> dict[str, Any]:
        page = self.page
        if selector:
            locator = page.locator(selector)
        elif href:
            escaped = href.replace('"', '\\"')
            locator = page.locator(f'a[href="{escaped}"]')
            if locator.count() == 0:
                locator = page.locator(f'a[href*="{escaped}"]')
        elif text:
            locator = page.get_by_role("link", name=text)
            if locator.count() == 0:
                locator = page.get_by_text(text)
        else:
            raise BrowserError("bad_request", "click needs a selector, link text or href")
        if locator.count() == 0:
            raise BrowserError("not_found", "no element matches")
        locator.first.click(timeout=timeout_ms)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=min(timeout_ms, 10_000))
        except Exception:
            pass
        self._ensure_public(page)
        return self._summary(page)

    def fill(
        self,
        selector: str,
        value: str,
        *,
        submit: bool = False,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
    ) -> dict[str, Any]:
        page = self.page
        locator = page.locator(selector)
        if locator.count() == 0:
            raise BrowserError("not_found", "no field matches the selector")
        locator.first.fill(value, timeout=timeout_ms)
        if submit:
            locator.first.press("Enter")
            try:
                page.wait_for_load_state("domcontentloaded", timeout=min(timeout_ms, 10_000))
            except Exception:
                pass
            self._ensure_public(page)
        result = self._summary(page)
        result["filled"] = selector
        return result

    def tabs(self, *, op: str = "list", index: Any = None) -> dict[str, Any]:
        if op == "new":
            if len(self.pages) >= MAX_TABS:
                raise BrowserError("too_many_tabs", f"at most {MAX_TABS} tabs are allowed")
            self._context.new_page()
            self._current = len(self.pages) - 1
        elif op == "switch":
            try:
                position = int(index)
            except (TypeError, ValueError):
                raise BrowserError("bad_request", "switch needs an integer index") from None
            if not 0 <= position < len(self.pages):
                raise BrowserError("not_found", f"no tab at index {position}")
            self._current = position
        elif op == "close":
            pages = self.pages
            if len(pages) <= 1:
                raise BrowserError("bad_request", "cannot close the last tab")
            pages[self._current].close()
            self._current = max(0, self._current - 1)
        elif op != "list":
            raise BrowserError("bad_request", f"unknown tabs operation {op!r}")
        pages = self.pages
        return {
            "ok": True,
            "current": self._current,
            "tabs": [
                {"index": position, "url": page.url, "title": self._title(page)}
                for position, page in enumerate(pages)
            ],
        }

    def state(self, *, op: str = "save") -> dict[str, Any]:
        if op == "save":
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self._context.storage_state(path=str(self.state_path))
            try:
                self.state_path.chmod(0o600)
            except OSError:
                pass
            data = json.loads(self.state_path.read_text(encoding="utf-8") or "{}")
            return {
                "ok": True,
                "op": "save",
                "path": str(self.state_path),
                "cookies": len(data.get("cookies") or []),
                "origins": len(data.get("origins") or []),
            }
        if op == "load":
            if not self.state_path.is_file():
                raise BrowserError("no_state", "no saved browser state in this sandbox")
            self._new_context()
            return {"ok": True, "op": "load", "path": str(self.state_path), "tabs": len(self.pages)}
        if op == "reset":
            if self.state_path.exists():
                self.state_path.unlink()
            self._new_context()
            return {"ok": True, "op": "reset", "path": str(self.state_path)}
        raise BrowserError("bad_request", f"unknown state operation {op!r}")


def make_server(service: BrowserService, host: str = "127.0.0.1", port: int = 8765) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, payload: dict[str, Any], status: int = 200) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            self._send({"ok": True, "service": "freeagent-browser", "version": PROTOCOL})

        def do_POST(self) -> None:  # noqa: N802 - http.server API
            if self.path.rstrip("/") != "/action":
                self._send({"ok": False, "error": "not_found"}, 404)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length <= 0 or length > 4_000_000:
                self._send({"ok": False, "error": "bad_request", "message": "missing body"}, 400)
                return
            try:
                request = json.loads(self.rfile.read(length))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._send({"ok": False, "error": "bad_json"}, 400)
                return
            if not isinstance(request, dict):
                self._send({"ok": False, "error": "bad_json"}, 400)
                return
            self._send(service.handle(request))

        def log_message(self, fmt: str, *args: Any) -> None:
            # Request bodies carry URLs and form values; never write them to disk.
            pass

    # Plain HTTPServer, not ThreadingHTTPServer: the Playwright sync API is bound
    # to the thread that created it, so every request must run on that thread.
    httpd = HTTPServer((host, port), Handler)
    httpd.service = service  # type: ignore[attr-defined]
    return httpd


def client_call(port: int, request: dict[str, Any], *, timeout: float = 120.0) -> dict[str, Any]:
    import urllib.request

    body = json.dumps(request).encode("utf-8")
    url = f"http://127.0.0.1:{port}/action"
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Free-Ares browser daemon")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the browser and the local endpoint")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--state", default="state.json")
    serve.add_argument("--headed", action="store_true")

    client = sub.add_parser("client", help="send one action to a running daemon")
    client.add_argument("--port", type=int, default=8765)
    client.add_argument("--b64", required=True, help="base64-encoded JSON request")
    client.add_argument("--timeout", type=float, default=120.0)

    args = parser.parse_args(argv)
    if args.command == "client":
        request = json.loads(base64.b64decode(args.b64).decode("utf-8"))
        try:
            reply = client_call(args.port, request, timeout=args.timeout)
        except Exception as exc:
            print(json.dumps({"ok": False, "error": "daemon_unreachable", "message": str(exc)}))
            return 1
        print(json.dumps(reply, ensure_ascii=False))
        return 0 if reply.get("ok") else 1

    policy = UrlPolicy()
    driver = PlaywrightDriver(args.state, policy=policy, headless=not args.headed)
    driver.start()
    service = BrowserService(driver, policy)
    httpd = make_server(service, port=args.port)
    service.on_close = lambda: threading.Thread(target=httpd.shutdown, daemon=True).start()
    print(json.dumps({"ok": True, "listening": args.port}), flush=True)
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        driver.close()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
