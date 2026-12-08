"""The browser toolset the agents call, and its workspace wiring."""

from __future__ import annotations

import json
import stat

import pytest

from freeagent.browser.policy import BrowserBlocked
from freeagent.browser.session import BrowserError
from freeagent.browser.tools import BROWSER_TOOLS, BrowserTools
from freeagent.mini.tools import Workspace

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.state = b'{"cookies": [{"name": "sid"}], "origins": []}'
        self.blocked: str | None = None

    def call(self, action: str, **params):
        self.calls.append((action, params))
        if self.blocked:
            raise BrowserBlocked(self.blocked)
        if action == "open":
            return {"ok": True, "url": params["url"], "title": "Example", "tab": 0, "tabs": 1}
        if action == "read":
            return {"ok": True, "url": "https://example.com/", "title": "Example", "text": "Hello world"}
        if action == "screenshot":
            return {"ok": True, "path": "/home/user/.freeagent-browser/shot.png", "bytes": len(PNG)}
        if action == "click":
            return {"ok": True, "url": "https://example.com/next", "title": "Next"}
        if action == "fill":
            return {"ok": True, "url": "https://example.com/", "filled": params["selector"]}
        if action == "tabs":
            return {"ok": True, "current": 0, "tabs": [{"index": 0, "url": "about:blank", "title": ""}]}
        raise AssertionError(f"unexpected action {action}")

    def save_state(self):
        return {"ok": True, "op": "save", "path": "/home/user/.freeagent-browser/state.json"}

    def export_state(self) -> bytes:
        return self.state

    def import_state(self, data: bytes):
        self.state = data
        return {"ok": True, "op": "load"}

    def reset_state(self):
        self.state = b"{}"
        return {"ok": True, "op": "reset"}

    def screenshot_bytes(self, path: str) -> bytes:
        return PNG

    def stop(self) -> None:
        self.calls.append(("stop", {}))


@pytest.fixture()
def tools(tmp_path) -> BrowserTools:
    return BrowserTools(FakeSession(), tmp_path)


def test_schemas_cover_every_tool(tools: BrowserTools) -> None:
    schemas = tools.schemas()
    assert {schema["function"]["name"] for schema in schemas} == set(BROWSER_TOOLS)
    assert all(schema["function"]["description"] for schema in schemas)
    assert all(schema["type"] == "function" for schema in schemas)


def test_open_returns_the_page_summary(tools: BrowserTools) -> None:
    reply = json.loads(tools.dispatch("browser_open", {"url": "https://example.com/"}))
    assert reply["title"] == "Example"
    assert tools.session.calls[-1] == ("open", {"url": "https://example.com/", "new_tab": False})


def test_read_prints_title_url_and_text(tools: BrowserTools) -> None:
    text = tools.dispatch("browser_read", {"max_chars": 100})
    assert text.splitlines()[0] == "Example"
    assert "https://example.com/" in text
    assert "Hello world" in text


def test_blocked_urls_are_reported_without_a_traceback(tools: BrowserTools) -> None:
    tools.session.blocked = "metadata endpoint 169.254.169.254"
    assert tools.dispatch("browser_open", {"url": "http://169.254.169.254/"}) == (
        "BLOCKED: metadata endpoint 169.254.169.254"
    )


def test_browser_errors_are_reported(tools: BrowserTools) -> None:
    def boom(action: str, **params):
        raise BrowserError("not_found", "no element matches")

    tools.session.call = boom  # type: ignore[method-assign]
    assert tools.dispatch("browser_click", {"selector": "#missing"}) == (
        "ERROR: browser not_found: no element matches"
    )


def test_screenshot_is_saved_private(tools: BrowserTools, tmp_path) -> None:
    reply = json.loads(tools.dispatch("browser_screenshot", {"full_page": True}))
    target = tmp_path / reply["path"]
    assert target.is_file()
    assert target.read_bytes() == PNG
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert reply["path"].startswith(".freeagent/browser/screenshots/")


def test_state_save_load_reset_round_trip(tools: BrowserTools, tmp_path) -> None:
    saved = json.loads(tools.dispatch("browser_state", {"op": "save"}))
    state_file = tmp_path / saved["saved_to"]
    assert state_file.read_bytes() == tools.session.state
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600

    status = json.loads(tools.dispatch("browser_state", {"op": "status"}))
    assert status["saved"] is True

    loaded = json.loads(tools.dispatch("browser_state", {"op": "load"}))
    assert loaded["op"] == "load"

    tools.dispatch("browser_state", {"op": "reset"})
    assert not state_file.exists()
    assert json.loads(tools.dispatch("browser_state", {"op": "status"}))["saved"] is False


def test_load_without_a_saved_state_is_an_error(tools: BrowserTools) -> None:
    assert tools.dispatch("browser_state", {"op": "load"}).startswith("ERROR: no saved browser state")


def test_fill_never_stores_the_value(tools: BrowserTools, tmp_path) -> None:
    tools.dispatch("browser_fill", {"selector": "#password", "value": "hunter2", "submit": True})
    written = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert all(b"hunter2" not in path.read_bytes() for path in written)
    assert tools.session.calls[-1] == ("fill", {"selector": "#password", "value": "hunter2", "submit": True})


def test_close_stops_the_session(tools: BrowserTools) -> None:
    assert json.loads(tools.dispatch("browser_close", {}))["closed"] is True
    assert tools.session.calls[-1] == ("stop", {})


def test_unknown_tool_is_rejected(tools: BrowserTools) -> None:
    assert tools.dispatch("browser_launch_missiles", {}) == "ERROR: unknown browser tool 'browser_launch_missiles'"


def test_workspace_exposes_and_dispatches_browser_tools(tmp_path) -> None:
    tools = BrowserTools(FakeSession(), tmp_path)
    workspace = Workspace(tmp_path, browser=tools)

    names = {schema["function"]["name"] for schema in workspace.schemas()}
    assert set(BROWSER_TOOLS) <= names
    assert json.loads(workspace.dispatch("browser_open", {"url": "https://example.com/"}))["title"] == "Example"


def test_workspace_without_a_browser_is_unchanged(tmp_path) -> None:
    workspace = Workspace(tmp_path)
    names = {schema["function"]["name"] for schema in workspace.schemas()}
    assert not (set(BROWSER_TOOLS) & names)
    assert workspace.dispatch("browser_open", {"url": "https://example.com/"}).startswith("ERROR")
