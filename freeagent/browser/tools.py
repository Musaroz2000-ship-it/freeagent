"""Browser tools exposed to the Free-Ares agents.

The toolkit plugs into :class:`freeagent.mini.tools.Workspace` the same way the
GitHub and cloud toolkits do, so the multi-agent engine, the web platform and
the Telegram bot share one implementation.

The browser itself runs in the project's E2B sandbox. What the server keeps is
only the storage state (cookies and local storage, mode 0600) and the
screenshots, both under ``<workspace>/.freeagent/browser/``. Form values typed
by ``browser_fill`` are never stored anywhere.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from ..safefs import FILE, MISSING, SafePathError, SafeRoot, safe_parts
from .daemon import clean_name
from .policy import BrowserBlocked
from .session import MAX_DOWNLOAD_BYTES, BrowserError, BrowserSession, BrowserUnavailable

MAX_TOOL_OUTPUT = 12_000
MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024
DEFAULT_DOWNLOAD_DIR = "downloads"
DOWNLOAD_LEDGER = "downloads.json"
DOWNLOAD_LEDGER_LIMIT = 100
MAX_FILENAME = 120
BROWSER_TOOLS = (
    "browser_open",
    "browser_read",
    "browser_screenshot",
    "browser_follow",
    "browser_click",
    "browser_fill",
    "browser_download",
    "browser_tabs",
    "browser_state",
    "browser_close",
)


def sanitize_filename(name: str, *, fallback: str = "download") -> str:
    """A single, harmless file name: no directories, no control characters."""
    return clean_name(name, fallback=fallback)[:MAX_FILENAME]


def safe_download_dir(value: str | None) -> str:
    """Normalise a workspace-relative download directory or raise."""
    text = (DEFAULT_DOWNLOAD_DIR if value is None else value).strip()
    if text in ("", "."):
        return ""
    if text.startswith(("/", "~", "\\")) or (len(text) > 1 and text[1] == ":"):
        raise SafePathError("download directory must be relative to the project")
    parts = safe_parts(text.rstrip("/"))
    if any(part.startswith(".") for part in parts):
        raise SafePathError("downloads cannot go into hidden directories")
    return "/".join(parts)


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _truncate(text: str, limit: int = MAX_TOOL_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n... [truncated {len(text) - limit} chars]"


def _json(data: Any) -> str:
    return _truncate(json.dumps(data, indent=2, ensure_ascii=False, default=str))


class BrowserTools:
    """Namespaced browser tools bound to one project sandbox."""

    def __init__(self, session: BrowserSession, workspace_root: str | Path) -> None:
        self.session = session
        self.workspace_root = Path(workspace_root).resolve()
        self.state_dir = self.workspace_root / ".freeagent" / "browser"

    @staticmethod
    def names() -> frozenset[str]:
        return frozenset(BROWSER_TOOLS)

    def handles(self, name: str) -> bool:
        return name in self.names()

    # -- schemas ----------------------------------------------------------

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "browser_open",
                    "description": (
                        "Open a public http(s) URL in the sandbox browser and return its title, "
                        "final URL and tab index. Private networks, localhost and cloud metadata "
                        "addresses are refused."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string", "description": "Absolute http or https URL"},
                            "new_tab": {"type": "boolean", "description": "Open in a new tab"},
                        },
                        "required": ["url"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_read",
                    "description": "Read the title, URL and visible text of the current tab.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "max_chars": {"type": "integer", "description": "Text limit, default 4000"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_screenshot",
                    "description": (
                        "Take a PNG screenshot of the current tab and save it in the project "
                        "workspace under .freeagent/browser/screenshots/."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "full_page": {"type": "boolean", "description": "Capture the whole page"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_follow",
                    "description": "Follow a link in the current tab by its text or its href.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "description": "Visible link text"},
                            "href": {"type": "string", "description": "Exact or partial href"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_click",
                    "description": "Click an element in the current tab by CSS selector or visible text.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "selector": {"type": "string", "description": "CSS selector"},
                            "text": {"type": "string", "description": "Visible text to click"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_fill",
                    "description": (
                        "Fill a form field by CSS selector. Values are typed into the page and "
                        "never stored by Free-Ares."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "selector": {"type": "string", "description": "CSS selector of the field"},
                            "value": {"type": "string", "description": "Text to type"},
                            "submit": {"type": "boolean", "description": "Press Enter after typing"},
                        },
                        "required": ["selector", "value"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_download",
                    "description": (
                        "Download a file into the project workspace from a public URL or by "
                        "clicking a link that starts a download. The file is saved inside the "
                        "project (default directory downloads/), never executed or opened, and "
                        "the result reports name, MIME type, size, source URL and time."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "url": {"type": "string", "description": "Public http(s) URL to download"},
                            "selector": {
                                "type": "string",
                                "description": "CSS selector of a link or button that starts a download",
                            },
                            "text": {
                                "type": "string",
                                "description": "Visible text of a link that starts a download",
                            },
                            "dest": {
                                "type": "string",
                                "description": "Workspace-relative directory, default downloads",
                            },
                            "filename": {"type": "string", "description": "Override the saved file name"},
                            "max_bytes": {
                                "type": "integer",
                                "description": "Size limit in bytes, default and maximum 5 MiB",
                            },
                            "timeout": {
                                "type": "integer",
                                "description": "Seconds to wait for the download, default 60",
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_tabs",
                    "description": "List, open, switch or close browser tabs.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "op": {
                                "type": "string",
                                "enum": ["list", "new", "switch", "close"],
                                "description": "Tab operation, default list",
                            },
                            "index": {"type": "integer", "description": "Tab index for switch"},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_state",
                    "description": (
                        "Save, load or reset the browser profile (cookies and local storage) in "
                        "the project workspace. No passwords are stored."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "op": {"type": "string", "enum": ["save", "load", "reset", "status"]},
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "browser_close",
                    "description": "Close the browser and free the sandbox memory it uses.",
                    "parameters": {"type": "object", "properties": {}},
                },
            },
        ]

    # -- dispatch ---------------------------------------------------------

    def dispatch(self, name: str, arguments: dict[str, Any]) -> str:
        if name not in self.names():
            return f"ERROR: unknown browser tool {name!r}"
        try:
            return getattr(self, f"_tool_{name}")(**arguments)
        except BrowserBlocked as exc:
            return f"BLOCKED: {exc.reason}"
        except BrowserUnavailable as exc:
            return f"ERROR: browser unavailable: {exc}"
        except BrowserError as exc:
            return f"ERROR: browser {exc.code}: {exc.message}"
        except (ValueError, TypeError, OSError) as exc:
            return f"ERROR: {type(exc).__name__}: {exc}"

    # -- handlers ---------------------------------------------------------

    def _tool_browser_open(self, url: str, new_tab: bool = False) -> str:
        return _json(self.session.call("open", url=str(url), new_tab=bool(new_tab)))

    def _tool_browser_read(self, max_chars: int = 4000) -> str:
        reply = self.session.call("read", max_chars=int(max_chars))
        return _truncate(f"{reply.get('title', '')}\n{reply.get('url', '')}\n\n{reply.get('text', '')}")

    def _tool_browser_screenshot(self, full_page: bool = False) -> str:
        reply = self.session.call("screenshot", full_page=bool(full_page))
        remote = str(reply.get("path") or "")
        if not remote:
            raise BrowserError("screenshot_failed", "the daemon returned no path")
        data = self.session.screenshot_bytes(remote)
        if len(data) > MAX_SCREENSHOT_BYTES:
            raise BrowserError("screenshot_too_large", f"{len(data)} bytes")
        target = self.state_dir / "screenshots" / f"{int(time.time() * 1000)}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        self._write_private(target, data)
        return _json(
            {
                "ok": True,
                "path": str(target.relative_to(self.workspace_root)),
                "bytes": len(data),
                "url": reply.get("url"),
                "title": reply.get("title"),
            }
        )

    def _tool_browser_follow(self, text: str | None = None, href: str | None = None) -> str:
        if not text and not href:
            return "ERROR: give either text or href"
        return _json(self.session.call("click", text=text, href=href))

    def _tool_browser_click(self, selector: str | None = None, text: str | None = None) -> str:
        if not selector and not text:
            return "ERROR: give either selector or text"
        return _json(self.session.call("click", selector=selector, text=text))

    def _tool_browser_fill(self, selector: str, value: str, submit: bool = False) -> str:
        return _json(self.session.call("fill", selector=selector, value=value, submit=bool(submit)))

    def _tool_browser_download(
        self,
        url: str | None = None,
        selector: str | None = None,
        text: str | None = None,
        dest: str | None = DEFAULT_DOWNLOAD_DIR,
        filename: str | None = None,
        max_bytes: int = MAX_DOWNLOAD_BYTES,
        timeout: int = 60,
    ) -> str:
        if not url and not selector and not text:
            return "ERROR: give a url, or a selector/text of a link to click"
        try:
            relative_dir = safe_download_dir(dest)
        except SafePathError as exc:
            return f"ERROR: unsafe download directory: {exc}"
        limit = max(1024, min(int(max_bytes), MAX_DOWNLOAD_BYTES))
        result = self.session.download(
            url=url, selector=selector, text=text, timeout=float(timeout), max_bytes=limit
        )
        data = result["data"]
        if len(data) > limit:
            raise BrowserError("too_large", f"{len(data)} bytes, limit {limit}")
        name = sanitize_filename(filename or result.get("filename") or "download")
        root = SafeRoot(self.workspace_root)
        try:
            with root:
                if relative_dir:
                    root.mkdir(relative_dir)
                relative = self._unique_name(root, relative_dir, name)
                root.write_bytes(relative, data, mode=0o644)
        except SafePathError as exc:
            raise BrowserError("unsafe_path", str(exc)) from None
        meta = {
            "ok": True,
            "path": relative,
            "filename": relative.rsplit("/", 1)[-1],
            "size": len(data),
            "content_type": result.get("content_type") or "application/octet-stream",
            "url": result.get("url"),
            "requested_url": result.get("requested_url"),
            "redirects": result.get("redirects") or [],
            "sha256": result.get("sha256") or hashlib.sha256(data).hexdigest(),
            "downloaded_at": _utc_now(),
            "executed": False,
        }
        self._record_download(meta)
        return _json(meta)

    @staticmethod
    def _unique_name(root: SafeRoot, relative_dir: str, name: str) -> str:
        stem, dot, extension = name.rpartition(".")
        if not dot:
            stem, extension = name, ""
        for index in range(100):
            if index == 0:
                candidate = name
            else:
                candidate = f"{stem}-{index}.{extension}" if extension else f"{stem}-{index}"
            relative = f"{relative_dir}/{candidate}" if relative_dir else candidate
            if root.kind(relative) == MISSING:
                return relative
        raise BrowserError("collision", "too many files with the same name")

    def _record_download(self, meta: dict[str, Any]) -> None:
        """Keep the last downloads in a private ledger; never the file contents."""
        relative = f".freeagent/browser/{DOWNLOAD_LEDGER}"
        try:
            with SafeRoot(self.workspace_root) as root:
                entries: Any = []
                if root.kind(relative) == FILE:
                    entries = json.loads(root.read_bytes(relative).decode("utf-8"))
                if not isinstance(entries, list):
                    entries = []
                entries.append(meta)
                del entries[:-DOWNLOAD_LEDGER_LIMIT]
                root.mkdir(".freeagent/browser")
                root.write_bytes(
                    relative,
                    json.dumps(entries, indent=2, ensure_ascii=False).encode("utf-8"),
                    mode=0o600,
                )
        except (SafePathError, OSError, ValueError, json.JSONDecodeError):
            # The ledger is a convenience; a failure must not lose the download.
            pass

    def _tool_browser_tabs(self, op: str = "list", index: int | None = None) -> str:
        return _json(self.session.call("tabs", op=str(op), index=index))

    def _tool_browser_state(self, op: str = "save") -> str:
        local = self.state_dir / "state.json"
        if op == "status":
            return _json(
                {
                    "ok": True,
                    "saved": local.is_file(),
                    "bytes": local.stat().st_size if local.is_file() else 0,
                    "path": str(local.relative_to(self.workspace_root)),
                }
            )
        if op == "save":
            reply = self.session.save_state()
            data = self.session.export_state()
            local.parent.mkdir(parents=True, exist_ok=True)
            self._write_private(local, data)
            return _json({**reply, "saved_to": str(local.relative_to(self.workspace_root)), "bytes": len(data)})
        if op == "load":
            if not local.is_file():
                return "ERROR: no saved browser state in this project"
            reply = self.session.import_state(local.read_bytes())
            return _json({**reply, "loaded_from": str(local.relative_to(self.workspace_root))})
        if op == "reset":
            reply = self.session.reset_state()
            if local.exists():
                local.unlink()
            return _json(reply)
        return f"ERROR: unknown state operation {op!r}"

    def _tool_browser_close(self) -> str:
        self.session.stop()
        return _json({"ok": True, "closed": True})

    @staticmethod
    def _write_private(path: Path, data: bytes) -> None:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(descriptor, data)
        finally:
            os.close(descriptor)
