"""HTTP client for the existing Free-Ares REST API.

The Telegram bot is a client of the product API, not a second engine: it logs in
with the admin account, creates projects and starts runs exactly like the web UI.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, Mapping[str, str], bytes]]


class FreeAgentAPIError(RuntimeError):
    def __init__(self, message: str, *, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class FreeAgentAPI:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        username: str | None = None,
        password: str | None = None,
        token: str | None = None,
        timeout: float = 120.0,
        transport: Transport | None = None,
    ) -> None:
        self.base_url = (base_url or os.getenv("FREEAGENT_API_URL") or "http://127.0.0.1:8000").rstrip("/")
        self.username = username or os.getenv("FREEAGENT_API_USER") or "admin"
        self.password = password if password is not None else os.getenv("FREEAGENT_API_PASSWORD", "")
        self.token = token
        self.timeout = timeout
        self._transport = transport or self._http_transport

    # -- plumbing ---------------------------------------------------------

    def _http_transport(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, Mapping[str, str], bytes]:
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers or {}), exc.read()
        except urllib.error.URLError as exc:
            raise FreeAgentAPIError(f"FreeAgent API is unreachable: {exc.reason}") from None

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        raw: bytes | None = None,
        query: dict[str, Any] | None = None,
        content_type: str | None = None,
        auth: bool = True,
        retry_auth: bool = True,
    ) -> tuple[Any, Mapping[str, str]]:
        url = f"{self.base_url}{path}"
        if query:
            clean = {k: v for k, v in query.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        headers = {"Accept": "application/json", "User-Agent": "freeagent-telegram/1.0"}
        if auth:
            if not self.token:
                self.login()
            headers["Authorization"] = f"Bearer {self.token}"
        body: bytes | None = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            body = raw
            headers["Content-Type"] = content_type or "application/octet-stream"

        status, response_headers, payload = self._transport(method, url, headers, body)
        if status == 401 and auth and retry_auth:
            self.login()
            return self.request(
                method,
                path,
                json_body=json_body,
                raw=raw,
                query=query,
                content_type=content_type,
                auth=auth,
                retry_auth=False,
            )
        if status >= 400:
            raise FreeAgentAPIError(_detail(payload, status), status=status)
        return _decode(payload, response_headers), response_headers

    def login(self) -> str:
        if not self.password:
            raise FreeAgentAPIError(
                "FREEAGENT_API_PASSWORD is not set; the bot cannot log in to the Free-Ares API."
            )
        status, headers, payload = self._transport(
            "POST",
            f"{self.base_url}/api/auth/login",
            {"Content-Type": "application/json", "Accept": "application/json"},
            json.dumps({"username": self.username, "password": self.password}).encode("utf-8"),
        )
        if status >= 400:
            raise FreeAgentAPIError(_detail(payload, status), status=status)
        cookie = headers.get("Set-Cookie") or headers.get("set-cookie") or ""
        token = ""
        for part in cookie.split(";"):
            name, _, value = part.strip().partition("=")
            if name in {"fa_session", "session"} and value:
                token = value
                break
        if not token:
            data = _decode(payload, headers)
            token = str((data or {}).get("token") or "")
        if not token:
            raise FreeAgentAPIError("login succeeded but no session token was returned")
        self.token = token
        return token

    # -- system -----------------------------------------------------------

    def health(self) -> dict[str, Any]:
        data, _ = self.request("GET", "/api/health", auth=False)
        return data if isinstance(data, dict) else {}

    # -- projects ---------------------------------------------------------

    def list_projects(self) -> list[dict[str, Any]]:
        data, _ = self.request("GET", "/api/projects")
        return (data or {}).get("projects", []) if isinstance(data, dict) else []

    def create_project(self, name: str, goal: str = "", config: dict[str, Any] | None = None) -> dict[str, Any]:
        data, _ = self.request(
            "POST", "/api/projects", json_body={"name": name[:80], "goal": goal[:8000], "config": config or {}}
        )
        return (data or {}).get("project", {}) if isinstance(data, dict) else {}

    def chat(self, message: str, history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        data, _ = self.request(
            "POST",
            "/api/chat",
            json_body={"message": message[:4000], "history": (history or [])[-10:]},
        )
        return data if isinstance(data, dict) else {}

    def plan(self, goal: str, *, research: bool = True, security: bool = True) -> list[dict[str, Any]]:
        data, _ = self.request(
            "POST",
            "/api/plan",
            json_body={"goal": goal[:8000], "research": research, "security": security},
        )
        return (data or {}).get("plan", []) if isinstance(data, dict) else []

    def get_project(self, project_id: str) -> dict[str, Any]:
        data, _ = self.request("GET", f"/api/projects/{project_id}")
        return (data or {}).get("project", {}) if isinstance(data, dict) else {}

    def update_project(self, project_id: str, **fields: Any) -> dict[str, Any]:
        data, _ = self.request("PATCH", f"/api/projects/{project_id}", json_body=fields)
        return (data or {}).get("project", {}) if isinstance(data, dict) else {}

    def project_messages(self, project_id: str) -> list[dict[str, Any]]:
        data, _ = self.request("GET", f"/api/projects/{project_id}/messages")
        return (data or {}).get("messages", []) if isinstance(data, dict) else []

    # -- runs -------------------------------------------------------------

    def start_run(self, project_id: str, goal: str | None = None, *, resume: bool = False) -> dict[str, Any]:
        data, _ = self.request(
            "POST",
            f"/api/projects/{project_id}/runs",
            json_body={"goal": goal, "resume": resume},
        )
        return data if isinstance(data, dict) else {}

    def resume_run(self, project_id: str, goal: str | None = None) -> dict[str, Any]:
        data, _ = self.request(
            "POST", f"/api/projects/{project_id}/resume", json_body={"goal": goal}
        )
        return data if isinstance(data, dict) else {}

    def stop_run(self, run_id: str) -> dict[str, Any]:
        data, _ = self.request("POST", f"/api/runs/{run_id}/stop")
        return data if isinstance(data, dict) else {}

    def get_run(self, run_id: str) -> dict[str, Any]:
        data, _ = self.request("GET", f"/api/runs/{run_id}")
        return (data or {}).get("run", {}) if isinstance(data, dict) else {}

    def run_log(self, run_id: str, *, after: int = 0) -> list[dict[str, Any]]:
        data, _ = self.request("GET", f"/api/runs/{run_id}/log", query={"after": after})
        return data if isinstance(data, list) else []

    def list_runs(self, project_id: str, limit: int = 20) -> list[dict[str, Any]]:
        data, _ = self.request("GET", f"/api/projects/{project_id}/runs", query={"limit": limit})
        return (data or {}).get("runs", []) if isinstance(data, dict) else []

    # -- files ------------------------------------------------------------

    def tree(self, project_id: str, depth: int = 3) -> dict[str, Any]:
        data, _ = self.request("GET", f"/api/projects/{project_id}/tree", query={"depth": depth})
        return data if isinstance(data, dict) else {}

    def read_file(self, project_id: str, path: str) -> dict[str, Any]:
        data, _ = self.request("GET", f"/api/projects/{project_id}/file", query={"path": path})
        return data if isinstance(data, dict) else {}

    def write_file(self, project_id: str, path: str, content: str) -> dict[str, Any]:
        data, _ = self.request(
            "PUT", f"/api/projects/{project_id}/file", json_body={"path": path, "content": content}
        )
        return data if isinstance(data, dict) else {}

    def upload(self, project_id: str, path: str, data: bytes) -> dict[str, Any]:
        result, _ = self.request(
            "POST", f"/api/projects/{project_id}/upload", raw=data, query={"path": path}
        )
        return result if isinstance(result, dict) else {}

    def terminal(self, project_id: str, command: str) -> dict[str, Any]:
        data, _ = self.request(
            "POST", f"/api/projects/{project_id}/terminal/execute", json_body={"command": command}
        )
        return data.get("result", {}) if isinstance(data, dict) else {}

    def download(self, project_id: str, path: str) -> bytes:
        data, _ = self.request("GET", f"/api/projects/{project_id}/download", query={"path": path})
        return data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")

    # -- models and cloud -------------------------------------------------

    def models(self) -> dict[str, Any]:
        data, _ = self.request("GET", "/api/models")
        return data if isinstance(data, dict) else {}

    def budget(self) -> dict[str, Any]:
        data, _ = self.request("GET", "/api/models/budget")
        return data if isinstance(data, dict) else {}

    def settings(self) -> dict[str, Any]:
        data, _ = self.request("GET", "/api/settings")
        return data.get("settings", {}) if isinstance(data, dict) else {}

    def set_github_mode(self, mode: str) -> dict[str, Any]:
        data, _ = self.request("PUT", "/api/settings", json_body={"github_mode": mode})
        return data if isinstance(data, dict) else {}

    def pin_model(self, model: str | None) -> dict[str, Any]:
        data, _ = self.request("PUT", "/api/settings", json_body={"model_pin": model or ""})
        return data if isinstance(data, dict) else {}

    def cloud_status(self, project_id: str, *, refresh_usage: bool = False) -> dict[str, Any]:
        data, _ = self.request(
            "GET", f"/api/projects/{project_id}/cloud", query={"refresh_usage": refresh_usage}
        )
        return data if isinstance(data, dict) else {}

    def cloud_ensure(self, project_id: str) -> dict[str, Any]:
        data, _ = self.request("POST", f"/api/projects/{project_id}/cloud/ensure")
        return data if isinstance(data, dict) else {}

    def cloud_exec(
        self, project_id: str, command: str, *, cwd: str | None = None, timeout_seconds: int = 120
    ) -> dict[str, Any]:
        data, _ = self.request(
            "POST",
            f"/api/projects/{project_id}/cloud/exec",
            json_body={"command": command, "cwd": cwd, "timeout_seconds": timeout_seconds},
        )
        return data if isinstance(data, dict) else {}

    def cloud_pause(self, project_id: str) -> dict[str, Any]:
        data, _ = self.request("POST", f"/api/projects/{project_id}/cloud/pause")
        return data if isinstance(data, dict) else {}

    def cloud_account(self) -> dict[str, Any]:
        data, _ = self.request("GET", "/api/cloud")
        return data if isinstance(data, dict) else {}


def _decode(payload: bytes, headers: Mapping[str, str]) -> Any:
    if not payload:
        return {}
    content_type = (headers.get("Content-Type") or headers.get("content-type") or "").lower()
    if "json" in content_type or payload[:1] in (b"{", b"["):
        try:
            return json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
    return payload


def _detail(payload: bytes, status: int) -> str:
    try:
        data = json.loads(payload.decode("utf-8", errors="replace"))
        detail = data.get("detail") if isinstance(data, dict) else None
        if isinstance(detail, str) and detail:
            return detail
        if isinstance(detail, list):
            return "; ".join(str(item.get("msg", item)) if isinstance(item, dict) else str(item) for item in detail)
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass
    text = payload.decode("utf-8", errors="replace").strip()
    return text[:500] or f"HTTP {status}"
