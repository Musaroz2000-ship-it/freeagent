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

from freeagent.browser.daemon import (
    BrowserService,
    PlaywrightDriver,
    clean_name,
    client_call,
    download_filename,
    make_server,
)
from freeagent.browser.policy import BrowserBlocked, UrlPolicy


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

    def download(self, *, url=None, selector=None, text=None, timeout_ms=20000, max_bytes=0):
        self.calls.append(("download", (url, selector, text, max_bytes)))
        return {"ok": True, "path": "/home/user/.freeagent-browser/downloads/x/a.txt", "size": 3}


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


# -- download: the driver fetches one hop at a time -----------------------


class FakeResponse:
    def __init__(self, status: int, headers: dict[str, str] | None = None, body: bytes = b"", url: str = ""):
        self.status = status
        self.headers = headers or {}
        self.url = url
        self._body = body
        self.disposed = False

    def body(self) -> bytes:
        return self._body

    def dispose(self) -> None:
        self.disposed = True


class FakeRequest:
    """Stands in for ``APIRequestContext``; records every URL it is asked for."""

    def __init__(self, routes: dict[str, FakeResponse]) -> None:
        self.routes = routes
        self.seen: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.seen.append((url, kwargs))
        try:
            return self.routes[url]
        except KeyError:  # a test asked for something it did not plan
            raise AssertionError(f"unexpected request to {url}") from None


def _driver(tmp_path, routes: dict[str, FakeResponse]) -> tuple[PlaywrightDriver, FakeRequest]:
    policy = UrlPolicy(
        resolver=lambda host: {
            "example.com": ["93.184.216.34"],
            "internal.example": ["10.1.2.3"],
        }.get(host, [])
    )
    driver = PlaywrightDriver(tmp_path / "state.json", policy=policy)
    request = FakeRequest(routes)
    driver._context = type("Context", (), {"request": request})()
    return driver, request


def test_download_saves_the_file_and_reports_metadata(tmp_path) -> None:
    routes = {
        "https://example.com/a": FakeResponse(
            302, {"location": "/b"}, url="https://example.com/a"
        ),
        "https://example.com/b": FakeResponse(
            200,
            {
                "content-type": "text/plain; charset=utf-8",
                "content-disposition": 'attachment; filename="report.txt"',
            },
            body=b"hello",
            url="https://example.com/b",
        ),
    }
    driver, request = _driver(tmp_path, routes)

    result = driver.download(url="https://example.com/a")

    assert result["filename"] == "report.txt"
    assert result["size"] == 5
    assert result["content_type"] == "text/plain"
    assert result["url"] == "https://example.com/b"
    assert result["requested_url"] == "https://example.com/a"
    assert result["redirects"] == ["https://example.com/a"]
    assert (tmp_path / "downloads" / result["path"].split("/downloads/")[1]).read_bytes() == b"hello"
    assert [url for url, _ in request.seen] == ["https://example.com/a", "https://example.com/b"]
    assert all(kwargs["max_redirects"] == 0 for _, kwargs in request.seen)


def test_download_never_follows_a_redirect_to_metadata(tmp_path) -> None:
    routes = {
        "https://example.com/go": FakeResponse(
            302, {"location": "http://169.254.169.254/latest/meta-data/"}, url="https://example.com/go"
        )
    }
    driver, request = _driver(tmp_path, routes)

    with pytest.raises(BrowserBlocked):
        driver.download(url="https://example.com/go")

    assert [url for url, _ in request.seen] == ["https://example.com/go"]
    assert not (tmp_path / "downloads").exists() or not any((tmp_path / "downloads").iterdir())


def test_download_never_follows_a_redirect_to_a_private_host(tmp_path) -> None:
    routes = {
        "https://example.com/go": FakeResponse(
            302, {"location": "http://internal.example/admin"}, url="https://example.com/go"
        )
    }
    driver, request = _driver(tmp_path, routes)

    with pytest.raises(BrowserBlocked):
        driver.download(url="https://example.com/go")

    assert [url for url, _ in request.seen] == ["https://example.com/go"]


def test_download_stops_after_too_many_redirects(tmp_path) -> None:
    routes = {}
    for index in range(8):
        routes[f"https://example.com/{index}"] = FakeResponse(
            302, {"location": f"/{index + 1}"}, url=f"https://example.com/{index}"
        )
    driver, request = _driver(tmp_path, routes)

    with pytest.raises(Exception) as caught:
        driver.download(url="https://example.com/0")

    assert getattr(caught.value, "code", "") == "too_many_redirects"
    assert len(request.seen) == 6


def test_download_rejects_an_oversized_content_length(tmp_path) -> None:
    routes = {
        "https://example.com/big": FakeResponse(
            200, {"content-length": "10000000"}, body=b"x", url="https://example.com/big"
        )
    }
    driver, _ = _driver(tmp_path, routes)

    with pytest.raises(Exception) as caught:
        driver.download(url="https://example.com/big", max_bytes=1024)

    assert getattr(caught.value, "code", "") == "too_large"


def test_download_rejects_a_body_larger_than_the_limit(tmp_path) -> None:
    routes = {
        "https://example.com/big": FakeResponse(200, {}, body=b"x" * 2048, url="https://example.com/big")
    }
    driver, _ = _driver(tmp_path, routes)

    with pytest.raises(Exception) as caught:
        driver.download(url="https://example.com/big", max_bytes=1024)

    assert getattr(caught.value, "code", "") == "too_large"
    assert not list((tmp_path / "downloads").rglob("*.txt")) if (tmp_path / "downloads").exists() else True


def test_download_reports_http_errors(tmp_path) -> None:
    routes = {"https://example.com/missing": FakeResponse(404, {}, url="https://example.com/missing")}
    driver, _ = _driver(tmp_path, routes)

    with pytest.raises(Exception) as caught:
        driver.download(url="https://example.com/missing")

    assert getattr(caught.value, "code", "") == "http_status"


def test_download_filenames_are_sanitised() -> None:
    assert download_filename({"content-disposition": 'attachment; filename="../../etc/passwd"'}, "https://x/") == "passwd"
    assert download_filename({"content-disposition": "attachment; filename*=UTF-8''%D0%BE%D1%82%D1%87%D1%91%D1%82.txt"}, "https://x/") == "отчёт.txt"
    assert download_filename({}, "https://example.com/files/data.csv?token=1") == "data.csv"
    assert download_filename({}, "https://example.com/") == "download"
    assert clean_name("..") == "download"
    assert clean_name("a/b/../c.txt") == "c.txt"


def test_service_download_checks_the_url_before_the_driver(service: BrowserService) -> None:
    reply = service.handle({"action": "download", "url": "http://169.254.169.254/latest/meta-data/"})

    assert reply["ok"] is False
    assert reply["error"] == "blocked"
    assert service.driver.calls == []


def test_service_download_requires_a_target(service: BrowserService) -> None:
    reply = service.handle({"action": "download"})
    assert reply["ok"] is False
    assert reply["error"] == "bad_request"


def test_service_download_passes_the_request_through(service: BrowserService) -> None:
    reply = service.handle(
        {"action": "download", "url": "https://example.com/a.txt", "max_bytes": 2048, "timeout_ms": 5000}
    )
    assert reply["ok"] is True
    assert service.driver.calls == [("download", ("https://example.com/a.txt", None, None, 2048))]
