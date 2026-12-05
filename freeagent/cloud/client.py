"""Minimal TaskCloud REST client (stdlib only).

TaskCloud gives an agent a persistent Ubuntu microVM. This client covers the
subset FreeAgent needs: sandbox lifecycle, exec, files, ports, usage and the
account spend limit. It never enables paid features by itself; the budget guard
in :mod:`freeagent.cloud.budget` decides whether a sandbox may start.

Docs: https://task.cloud/docs/api-reference.md
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

API_BASE = "https://api.task.cloud/v1"
RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}
MAX_RETRY_AFTER = 30.0

# transport(method, url, headers, body) -> (status, headers, body)
Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, Mapping[str, str], bytes]]


class TaskCloudError(RuntimeError):
    """A failed TaskCloud call, with the provider error fields attached."""

    def __init__(
        self,
        message: str,
        *,
        status: int = 0,
        code: str = "",
        retryable: bool = False,
        request_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable
        self.request_id = request_id
        self.details = details or {}

    @property
    def exhausted(self) -> bool:
        return self.code in {"free_hours_exhausted", "spend_limit_reached", "payment_required"}


class TaskCloudAuthError(TaskCloudError):
    """The API key is missing, invalid or lacks a scope."""


class TaskCloudBudgetError(TaskCloudError):
    """A local guard refused an action that could cost money."""


def friendly_error(exc: TaskCloudError) -> str:
    if exc.code == "free_hours_exhausted":
        return (
            "TaskCloud free hours are used up. The free plan includes 20 one-time "
            "hours; no paid plan was started and nothing was charged. "
            "Pause/delete the sandbox or add free hours before continuing."
        )
    if exc.code == "spend_limit_reached":
        return "TaskCloud spend limit reached; the sandbox was not started."
    if exc.code == "concurrency_limit_reached":
        return "TaskCloud concurrent sandbox limit reached (free plan allows 2)."
    if exc.code == "payment_required":
        return "TaskCloud requires payment for this request; it was refused to avoid charges."
    return str(exc)


@dataclass
class ExecResult:
    command_id: str = ""
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    truncated: bool = False
    background: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    @property
    def output(self) -> str:
        text = self.stdout or ""
        if self.stderr:
            text += ("\n" if text else "") + self.stderr
        return text

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_ms": self.duration_ms,
            "truncated": self.truncated,
            "background": self.background,
        }


class TaskCloudClient:
    """Thin wrapper over the TaskCloud API with retries and redacted errors."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = 120.0,
        max_retries: int = 2,
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("TASKCLOUD_API_KEY", "")
        self.base_url = (base_url or os.getenv("TASKCLOUD_API_BASE") or API_BASE).rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self._transport = transport or self._http_transport
        self._sleep = sleep

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    # -- request plumbing -------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        raw: bytes | None = None,
        query: dict[str, Any] | None = None,
        content_type: str | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> tuple[Any, Mapping[str, str]]:
        if not self.api_key:
            raise TaskCloudAuthError(
                "TASKCLOUD_API_KEY is not set. Create a key at https://app.task.cloud "
                "and export it; FreeAgent never writes it to disk or logs.",
                status=401,
                code="unauthorized",
            )
        url = f"{self.base_url}{path}"
        if query:
            clean = {k: v for k, v in query.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": "freeagent-taskcloud/1.0",
        }
        if extra_headers:
            headers.update(extra_headers)
        body: bytes | None = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif raw is not None:
            body = raw
            headers["Content-Type"] = content_type or "application/octet-stream"

        last: TaskCloudError | None = None
        for attempt in range(self.max_retries + 1):
            try:
                status, response_headers, payload = self._transport(method, url, headers, body)
            except TaskCloudError:
                raise
            except OSError as exc:
                last = TaskCloudError(f"TaskCloud network error: {exc}", retryable=True)
                if attempt == self.max_retries:
                    raise last from None
                self._sleep(min(2**attempt, MAX_RETRY_AFTER))
                continue

            if 200 <= status < 300:
                return self._decode(payload, response_headers), response_headers

            error = self._error(status, payload, response_headers)
            last = error
            if not error.retryable or error.status not in RETRY_STATUSES or attempt == self.max_retries:
                raise error
            self._sleep(self._retry_delay(response_headers, attempt))
        raise last or TaskCloudError("TaskCloud request failed")

    @staticmethod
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

    @staticmethod
    def _error(status: int, payload: bytes, headers: Mapping[str, str]) -> TaskCloudError:
        code = ""
        message = ""
        retryable = status in RETRY_STATUSES
        request_id = headers.get("X-Request-Id") or headers.get("x-request-id") or ""
        details: dict[str, Any] = {}
        try:
            data = json.loads(payload.decode("utf-8", errors="replace"))
            error = data.get("error") or {}
            code = str(error.get("code") or "")
            message = str(error.get("message") or "")
            retryable = bool(error.get("retryable", retryable))
            request_id = str(error.get("request_id") or request_id)
            details = error.get("details") or {}
        except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
            message = payload.decode("utf-8", errors="replace")[:400]
        details = details if isinstance(details, dict) else {}
        friendly = friendly_error(
            TaskCloudError(message, status=status, code=code, retryable=retryable, details=details)
        )
        cls = TaskCloudAuthError if status in {401, 403} else TaskCloudError
        return cls(
            friendly,
            status=status,
            code=code,
            retryable=False if status in {401, 403} else retryable,
            request_id=request_id,
            details=details,
        )

    @staticmethod
    def _retry_delay(headers: Mapping[str, str], attempt: int) -> float:
        retry_after = headers.get("Retry-After") or headers.get("retry-after")
        if retry_after:
            try:
                return min(float(retry_after), MAX_RETRY_AFTER)
            except ValueError:
                pass
        return min(2**attempt, MAX_RETRY_AFTER)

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
            raise OSError(str(exc.reason)) from None

    # -- sandboxes --------------------------------------------------------

    def create_sandbox(
        self,
        *,
        template: str = "base",
        size: str = "default",
        name: str | None = None,
        auto_pause: dict[str, Any] | None = None,
        ttl_seconds: int | None = None,
        labels: dict[str, str] | None = None,
        metadata: dict[str, Any] | None = None,
        ports: list[dict[str, Any]] | None = None,
        wait: bool = True,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "template": template,
            "size": size,
            "auto_pause": auto_pause or {"enabled": True, "idle_timeout_seconds": 120},
            "always_on": False,
            "priority": "standard",
            "wait": wait,
        }
        if name:
            payload["name"] = name[:120]
        if ttl_seconds:
            payload["ttl_seconds"] = max(60, int(ttl_seconds))
        if labels:
            payload["labels"] = labels
        if metadata:
            payload["metadata"] = metadata
        if ports:
            payload["ports"] = ports[:20]
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        data, _ = self.request("POST", "/sandboxes", json_body=payload, extra_headers=headers)
        return data if isinstance(data, dict) else {}

    def get_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        data, _ = self.request("GET", f"/sandboxes/{sandbox_id}")
        return data if isinstance(data, dict) else {}

    def list_sandboxes(self, limit: int = 20) -> list[dict[str, Any]]:
        data, _ = self.request("GET", "/sandboxes", query={"limit": limit})
        entries = data.get("data", []) if isinstance(data, dict) else data
        return [entry for entry in (entries or []) if isinstance(entry, dict)]

    def pause_sandbox(self, sandbox_id: str, *, wait: bool = True) -> dict[str, Any]:
        data, _ = self.request("POST", f"/sandboxes/{sandbox_id}/pause", json_body={"wait": wait})
        return data if isinstance(data, dict) else {}

    def resume_sandbox(self, sandbox_id: str, *, wait: bool = True) -> dict[str, Any]:
        data, _ = self.request("POST", f"/sandboxes/{sandbox_id}/resume", json_body={"wait": wait})
        return data if isinstance(data, dict) else {}

    def delete_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        data, _ = self.request("DELETE", f"/sandboxes/{sandbox_id}")
        return data if isinstance(data, dict) else {}

    # -- exec and files ---------------------------------------------------

    def exec(
        self,
        sandbox_id: str,
        *,
        command: str | None = None,
        args: list[str] | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout_seconds: int = 300,
        background: bool = False,
    ) -> ExecResult:
        payload: dict[str, Any] = {"timeout_seconds": max(1, min(int(timeout_seconds), 600))}
        if command is not None:
            payload["command"] = command
        if args:
            payload["args"] = args
        if cwd:
            payload["cwd"] = cwd
        if env:
            payload["env"] = env
        if background:
            payload["background"] = True
        data, _ = self.request("POST", f"/sandboxes/{sandbox_id}/exec", json_body=payload)
        if not isinstance(data, dict):
            data = {}
        return ExecResult(
            command_id=str(data.get("command_id") or data.get("id") or ""),
            exit_code=data.get("exit_code"),
            stdout=str(data.get("stdout") or ""),
            stderr=str(data.get("stderr") or ""),
            duration_ms=int(data.get("duration_ms") or 0),
            truncated=bool(data.get("truncated")),
            background=bool(background),
            raw=data,
        )

    def commands(self, sandbox_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        data, _ = self.request("GET", f"/sandboxes/{sandbox_id}/commands", query={"limit": limit})
        entries = data.get("data", []) if isinstance(data, dict) else data
        return [entry for entry in (entries or []) if isinstance(entry, dict)]

    def get_command(self, sandbox_id: str, command_id: str) -> dict[str, Any]:
        data, _ = self.request("GET", f"/sandboxes/{sandbox_id}/commands/{command_id}")
        return data if isinstance(data, dict) else {}

    def write_file(self, sandbox_id: str, path: str, content: str | bytes, *, mode: str | None = None) -> dict[str, Any]:
        payload = content.encode("utf-8") if isinstance(content, str) else content
        query = {"path": path, "create_parents": "true"}
        if mode:
            query["mode"] = mode
        data, _ = self.request(
            "PUT",
            f"/sandboxes/{sandbox_id}/files/content",
            raw=payload,
            query=query,
            content_type="application/octet-stream",
        )
        return data if isinstance(data, dict) else {"ok": True}

    def read_file(self, sandbox_id: str, path: str) -> bytes:
        data, _ = self.request("GET", f"/sandboxes/{sandbox_id}/files/content", query={"path": path})
        return data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")

    def list_files(self, sandbox_id: str, path: str = "/home/user", *, recursive: bool = False) -> list[dict[str, Any]]:
        data, _ = self.request(
            "GET",
            f"/sandboxes/{sandbox_id}/files",
            query={"path": path, "recursive": "true" if recursive else "false"},
        )
        if isinstance(data, dict):
            entries = data.get("data") or data.get("entries") or []
        else:
            entries = data or []
        return [entry for entry in entries if isinstance(entry, dict)]

    def mkdir(self, sandbox_id: str, path: str) -> dict[str, Any]:
        data, _ = self.request(
            "POST", f"/sandboxes/{sandbox_id}/files/mkdir", json_body={"path": path, "parents": True}
        )
        return data if isinstance(data, dict) else {"ok": True}

    def move(self, sandbox_id: str, source: str, destination: str, *, overwrite: bool = False) -> dict[str, Any]:
        data, _ = self.request(
            "POST",
            f"/sandboxes/{sandbox_id}/files/move",
            json_body={"from": source, "to": destination, "overwrite": overwrite},
        )
        return data if isinstance(data, dict) else {"ok": True}

    def delete_path(self, sandbox_id: str, path: str, *, recursive: bool = True) -> dict[str, Any]:
        data, _ = self.request(
            "DELETE",
            f"/sandboxes/{sandbox_id}/files",
            query={"path": path, "recursive": "true" if recursive else "false"},
        )
        return data if isinstance(data, dict) else {"ok": True}

    # -- networking -------------------------------------------------------

    def expose_port(self, sandbox_id: str, port: int, *, visibility: str = "public") -> dict[str, Any]:
        data, _ = self.request(
            "POST",
            f"/sandboxes/{sandbox_id}/ports",
            json_body={"port": int(port), "visibility": visibility},
        )
        return data if isinstance(data, dict) else {}

    def list_ports(self, sandbox_id: str) -> list[dict[str, Any]]:
        data, _ = self.request("GET", f"/sandboxes/{sandbox_id}/ports")
        entries = data.get("data", []) if isinstance(data, dict) else data
        return [entry for entry in (entries or []) if isinstance(entry, dict)]

    # -- account ----------------------------------------------------------

    def usage(self, **params: Any) -> dict[str, Any]:
        data, _ = self.request("GET", "/usage", query=params)
        return data if isinstance(data, dict) else {}

    def limits(self) -> dict[str, Any]:
        data, _ = self.request("GET", "/limits")
        return data if isinstance(data, dict) else {}

    def account(self) -> dict[str, Any]:
        data, _ = self.request("GET", "/account")
        return data if isinstance(data, dict) else {}

    def set_spend_limit(self, monthly_limit_usd: float, *, on_limit: str = "pause_running") -> dict[str, Any]:
        data, _ = self.request(
            "PUT",
            "/account/spend-limit",
            json_body={"monthly_limit_usd": float(monthly_limit_usd), "on_limit": on_limit},
        )
        return data if isinstance(data, dict) else {}
