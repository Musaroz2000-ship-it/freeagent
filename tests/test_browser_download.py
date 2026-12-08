"""browser_download: workspace confinement, limits, metadata and the file API."""

from __future__ import annotations

import json
import stat

import pytest

from freeagent.browser.policy import BrowserBlocked
from freeagent.browser.session import BrowserError
from freeagent.browser.tools import (
    DOWNLOAD_LEDGER,
    MAX_FILENAME,
    BrowserTools,
    safe_download_dir,
    sanitize_filename,
)
from tests.conftest import make_project

PDF = b"%PDF-1.4\n" + b"0" * 64


class FakeSession:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.data = PDF
        self.filename = "report.pdf"
        self.content_type = "application/pdf"
        self.url = "https://example.com/report.pdf"
        self.error: Exception | None = None

    def download(self, *, url=None, selector=None, text=None, timeout=60.0, max_bytes=5 * 1024 * 1024):
        self.calls.append(
            {
                "url": url,
                "selector": selector,
                "text": text,
                "timeout": timeout,
                "max_bytes": max_bytes,
            }
        )
        if self.error is not None:
            raise self.error
        return {
            "ok": True,
            "filename": self.filename,
            "size": len(self.data),
            "content_type": self.content_type,
            "url": self.url,
            "requested_url": url,
            "redirects": [],
            "sha256": "ab" * 32,
            "data": self.data,
        }


@pytest.fixture()
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture()
def tools(tmp_path, session: FakeSession) -> BrowserTools:
    return BrowserTools(session, tmp_path)


def _download(tools: BrowserTools, **arguments) -> dict:
    arguments.setdefault("url", "https://example.com/report.pdf")
    reply = tools.dispatch("browser_download", arguments)
    assert not reply.startswith(("ERROR", "BLOCKED")), reply
    return json.loads(reply)


# -- naming and destinations ---------------------------------------------


def test_filenames_never_contain_directories() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("C:\\Windows\\evil.exe") == "evil.exe"
    assert sanitize_filename("..") == "download"
    assert sanitize_filename("") == "download"
    assert sanitize_filename("\x00bad\x1fname.txt") == "badname.txt"
    assert len(sanitize_filename("a" * 400 + ".txt")) <= MAX_FILENAME


def test_download_directories_must_be_relative() -> None:
    assert safe_download_dir(None) == "downloads"
    assert safe_download_dir("docs/files/") == "docs/files"
    assert safe_download_dir(".") == ""
    for bad in ("/etc", "~/x", "C:/x", "\\\\server\\share", "../x", "a/../../b", ".git/x", ".freeagent/x"):
        with pytest.raises(Exception):
            safe_download_dir(bad)


# -- the happy path -------------------------------------------------------


def test_download_writes_the_file_and_reports_metadata(tools: BrowserTools, tmp_path) -> None:
    meta = _download(tools, url="https://example.com/report.pdf")

    assert meta["path"] == "downloads/report.pdf"
    assert meta["filename"] == "report.pdf"
    assert meta["size"] == len(PDF)
    assert meta["content_type"] == "application/pdf"
    assert meta["url"] == "https://example.com/report.pdf"
    assert meta["requested_url"] == "https://example.com/report.pdf"
    assert meta["downloaded_at"].endswith("Z")
    assert meta["executed"] is False
    saved = tmp_path / "downloads" / "report.pdf"
    assert saved.read_bytes() == PDF
    assert stat.S_IMODE(saved.stat().st_mode) == 0o644


def test_download_creates_nested_destinations(tools: BrowserTools, tmp_path) -> None:
    meta = _download(tools, dest="docs/files")
    assert meta["path"] == "docs/files/report.pdf"
    assert (tmp_path / "docs" / "files" / "report.pdf").is_file()


def test_download_never_overwrites_an_existing_file(tools: BrowserTools, tmp_path) -> None:
    first = _download(tools)
    second = _download(tools)

    assert first["path"] == "downloads/report.pdf"
    assert second["path"] == "downloads/report-1.pdf"
    assert (tmp_path / "downloads" / "report.pdf").read_bytes() == PDF
    assert (tmp_path / "downloads" / "report-1.pdf").read_bytes() == PDF


def test_download_clamps_the_size_limit(tools: BrowserTools, session: FakeSession) -> None:
    _download(tools, max_bytes=10**9)
    assert session.calls[-1]["max_bytes"] == 5 * 1024 * 1024


def test_download_refuses_a_destination_that_is_a_file(tools: BrowserTools, tmp_path) -> None:
    (tmp_path / "downloads").write_text("not a directory")

    reply = tools.dispatch("browser_download", {"url": "https://example.com/report.pdf"})

    assert reply.startswith("ERROR:")
    assert (tmp_path / "downloads").read_text() == "not a directory"


def test_download_keeps_a_private_ledger(tools: BrowserTools, tmp_path) -> None:
    meta = _download(tools)

    ledger = tmp_path / ".freeagent" / "browser" / DOWNLOAD_LEDGER
    assert ledger.is_file()
    assert stat.S_IMODE(ledger.stat().st_mode) == 0o600
    entries = json.loads(ledger.read_text())
    assert entries[-1]["path"] == meta["path"]
    assert entries[-1]["sha256"] == meta["sha256"]
    assert PDF.decode("latin-1") not in ledger.read_text()


# -- refusals -------------------------------------------------------------


@pytest.mark.parametrize("dest", ["../escape", "/etc", "a/../../b", "~/x", ".git/hooks", ".freeagent"])
def test_download_refuses_unsafe_destinations(tools: BrowserTools, session: FakeSession, dest: str) -> None:
    reply = tools.dispatch("browser_download", {"url": "https://example.com/x", "dest": dest})

    assert reply.startswith("ERROR: unsafe download directory")
    assert session.calls == []


def test_download_refuses_a_symlinked_directory(tools: BrowserTools, tmp_path) -> None:
    outside = tmp_path.parent / "outside"
    outside.mkdir(exist_ok=True)
    (tmp_path / "downloads").symlink_to(outside)

    reply = tools.dispatch("browser_download", {"url": "https://example.com/report.pdf"})

    assert reply.startswith("ERROR:")
    assert list(outside.iterdir()) == []


def test_download_never_follows_a_symlinked_file(tools: BrowserTools, tmp_path) -> None:
    secret = tmp_path.parent / "secret.txt"
    secret.write_text("top secret")
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / "report.pdf").symlink_to(secret)

    meta = _download(tools)

    assert meta["path"] == "downloads/report-1.pdf"
    assert secret.read_text() == "top secret"


def test_download_refuses_an_oversized_payload(tools: BrowserTools, session: FakeSession) -> None:
    session.data = b"x" * 8192

    reply = tools.dispatch("browser_download", {"url": "https://example.com/big", "max_bytes": 1024})

    assert reply.startswith("ERROR: browser too_large")
    assert list(tools.workspace_root.rglob("*")) == []


def test_download_reports_a_blocked_url(tools: BrowserTools, session: FakeSession) -> None:
    session.error = BrowserBlocked("metadata endpoint 169.254.169.254")

    reply = tools.dispatch("browser_download", {"url": "http://169.254.169.254/latest/meta-data/"})

    assert reply == "BLOCKED: metadata endpoint 169.254.169.254"


def test_download_reports_download_errors(tools: BrowserTools, session: FakeSession) -> None:
    session.error = BrowserError("http_status", "404 from https://example.com/x")

    reply = tools.dispatch("browser_download", {"url": "https://example.com/x"})

    assert reply == "ERROR: browser http_status: 404 from https://example.com/x"


def test_download_requires_a_target(tools: BrowserTools) -> None:
    assert tools.dispatch("browser_download", {}).startswith("ERROR: give a url")


def test_download_accepts_a_click_target(tools: BrowserTools, session: FakeSession) -> None:
    _download(tools, url=None, selector="a.download")
    assert session.calls[-1]["selector"] == "a.download"


# -- the file API ---------------------------------------------------------


def test_downloaded_file_is_visible_through_the_file_api(server_factory) -> None:
    client = server_factory()
    project_id = make_project(client)
    workspace = client.app.state.services.projects.workspace_dir(project_id)
    session = FakeSession()
    session.data = b"hello from the browser\n"
    session.filename = "note.txt"
    session.content_type = "text/plain"
    tools = BrowserTools(session, workspace)

    meta = _download(tools, url="https://example.com/note.txt")

    tree = client.get(f"/api/projects/{project_id}/tree").json()["tree"]
    assert any(entry["name"] == "downloads" for entry in tree)
    listed = client.get(f"/api/projects/{project_id}/file", params={"path": meta["path"]})
    assert listed.status_code == 200, listed.text
    assert listed.json()["content"] == "hello from the browser\n"
    fetched = client.get(f"/api/projects/{project_id}/download", params={"path": meta["path"]})
    assert fetched.status_code == 200
    assert fetched.content == b"hello from the browser\n"
    assert f'attachment; filename="note.txt"' in fetched.headers["content-disposition"]
