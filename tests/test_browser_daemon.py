"""The browser daemon: request handling and the local JSON endpoint.

No Chromium and no network: the Playwright driver is replaced by a fake and the
HTTP layer talks to 127.0.0.1 on an ephemeral port.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import HTTPServer, ThreadingHTTPServer
from typing import Any

import pytest

from freeagent.browser.daemon import BrowserService, client_call, make_server
from freeagent.browser.policy import UrlPolicy


class FakeDriver:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.blocked: list[dict[str, str]] = []

    def health(self) -> dict[str, Any]:
        return {"running": True, "tabs": 1, "current": 0}

    def open(self, url: str, *, new_tab: bool = False, timeout_ms: int = 20000) -> dict[str, Any]:
        self.calls.append(("open", url))
        return {"ok": True, "url": url, "title": "Example", "tab": 0, "tabs": 1, "status": 200}

    def read(self, *, max_chars: int = 8000) -> dict[str, Any]:
        self.calls.append(("read", max_chars))
        return {"ok": True, "url": "https://example.com/", "title": "Example", "text": "hello", "truncated": False}

    def screenshot(self, *, full_page: bool = False) -> dict[str, Any]:
        self.calls.append(("screenshot", full_page))
        return {"ok": True, "path": "/home/user/.freeagent-browser/shot.png", "bytes": 12}

    def click(self, *, selector=None, text=None, href=None, timeout_ms: int = 20000) -> dict[str, Any]:
        self.calls.append(("click", (selector, text, href)))
        return {"ok": True, "url": "https://example.com/next"}

    def fill(self, selector: str, value: str, *, submit: bool = False, timeout_ms: int = 20000) -> dict[str, Any]:
        self.calls.append(("fill", (selector, value, submit)))
        return {"ok": True, "url": "https://example.com/", "filled": selector}

    def tabs(self, *, op: str = "list", index: Any = None) -> dict[str, Any]:
        self.calls.append(("tabs", (op, index)))
        return {"ok": True, "current": 0, "tabs": [{"index": 0, "url": "about:blank", "title": ""}]}

    def state(self, *, op: str = "save") -> dict[str, Any]:
        self.calls.append(("state", op))
        return {"ok": True, "op": op}

    def close(self) -> dict[str, Any]:
        self.calls.append(("close", None))
        return {"ok": True, "closed": True}


@pytest.fixture()
def service() -> BrowserService:
    policy = UrlPolicy(resolver=lambda host: ["93.184.216.34"] if host == "example.com" else [])
    return BrowserService(FakeDriver(), policy)


def test_health_reports_the_protocol(service: BrowserService) -> None:
    reply = service.handle({"action": "health"})
    assert reply["ok"] is True
    assert reply["version"] == 1
    assert reply["tabs"] == 1


def test_open_passes_a_public_url_to_the_driver(service: BrowserService) -> None:
    reply = service.handle({"action": "open", "url": "https://example.com/"})
    assert reply["ok"] is True
    assert reply["title"] == "Example"
    assert service.driver.calls == [("open", "https://example.com/")]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080/",
        "http://localhost/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "file:///etc/passwd",
    ],
)
def test_blocked_urls_never_reach_the_driver(service: BrowserService, url: str) -> None:
    reply = service.handle({"action": "open", "url": url})
    assert reply["ok"] is False
    assert reply["error"] == "blocked"
    assert service.driver.calls == []


def test_actions_are_dispatched_with_their_arguments(service: BrowserService) -> None:
    assert service.handle({"action": "read", "max_chars": 100})["ok"] is True
    assert service.handle({"action": "click", "text": "More"})["ok"] is True
    assert service.handle({"action": "fill", "selector": "#q", "value": "x"})["ok"] is True
    assert service.handle({"action": "tabs", "op": "new"})["ok"] is True
    assert service.handle({"action": "state", "op": "save"})["ok"] is True
    assert service.handle({"action": "screenshot", "full_page": True})["ok"] is True
    assert service.handle({"action": "close"})["closed"] is True
    assert [name for name, _ in service.driver.calls] == [
        "read",
        "click",
        "fill",
        "tabs",
        "state",
        "screenshot",
        "close",
    ]


def test_close_stops_the_daemon(service: BrowserService) -> None:
    stopped: list[bool] = []
    service.on_close = lambda: stopped.append(True)
    assert service.handle({"action": "close"})["closed"] is True
    assert stopped == [True]


def test_fill_without_selector_is_a_bad_request(service: BrowserService) -> None:
    reply = service.handle({"action": "fill", "value": "x"})
    assert reply == {"ok": False, "error": "bad_request", "message": "fill needs a selector"}


def test_unknown_action_is_reported(service: BrowserService) -> None:
    reply = service.handle({"action": "rm-rf"})
    assert reply["ok"] is False
    assert reply["error"] == "unknown_action"


def test_driver_failures_become_errors_not_crashes(service: BrowserService) -> None:
    def explode(url: str, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("page crashed")

    service.driver.open = explode  # type: ignore[method-assign]
    reply = service.handle({"action": "open", "url": "https://example.com/"})
    assert reply == {"ok": False, "error": "browser", "message": "RuntimeError: page crashed"}


@pytest.fixture()
def server(service: BrowserService):
    httpd = make_server(service, port=0)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield httpd
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _post(port: int, path: str, body: bytes) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_server_is_single_threaded(server) -> None:
    # Playwright's sync API is thread-bound: requests must stay on one thread.
    assert isinstance(server, HTTPServer)
    assert not isinstance(server, ThreadingHTTPServer)


def test_http_endpoint_answers_actions(server) -> None:
    port = server.server_address[1]
    status, reply = _post(port, "/action", json.dumps({"action": "health"}).encode())
    assert status == 200
    assert reply["ok"] is True

    with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as response:
        assert response.status == 200
        assert json.loads(response.read())["service"] == "freeagent-browser"


def test_http_endpoint_rejects_other_paths_and_bad_bodies(server) -> None:
    port = server.server_address[1]
    assert _post(port, "/nope", b"{}")[0] == 404
    assert _post(port, "/action", b"{not json")[0] == 400
    assert _post(port, "/action", b"[]")[0] == 400


def test_client_call_round_trips(server) -> None:
    port = server.server_address[1]
    reply = client_call(port, {"action": "open", "url": "https://example.com/"}, timeout=5)
    assert reply["ok"] is True
    assert reply["url"] == "https://example.com/"
