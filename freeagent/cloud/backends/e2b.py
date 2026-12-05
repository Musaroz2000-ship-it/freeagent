"""E2B adapter for the provider-neutral cloud backend interface.

The official SDK is imported lazily: the base Free-Ares install stays
dependency-light, while E2B users install the optional extra::

    pip install "freeagent[e2b]"

E2B bills per second while a sandbox runs. FreeAgent therefore uses the same
local budget guard as TaskCloud, keeps the session under one hour by default,
and creates sandboxes with ``on_timeout="pause"`` so an idle sandbox stops
billing instead of being killed with its files.
"""

from __future__ import annotations

import os
import posixpath
import shlex
import threading
import time
import uuid
from typing import Any

from ..client import ExecResult
from ..errors import CloudError, CloudUnavailableError

DEFAULT_SESSION_SECONDS = 3600
MAX_SESSION_SECONDS = 86400
BACKGROUND_DIR = "/tmp/freeagent"


class E2BError(CloudError):
    """A failed E2B SDK call."""


class E2BUnavailableError(CloudUnavailableError):
    """The optional E2B SDK is not installed."""


def _load_sandbox_class() -> type:
    try:
        from e2b import Sandbox
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        raise E2BUnavailableError(
            "E2B SDK is not installed. Run: pip install 'freeagent[e2b]'",
            code="sdk_missing",
        ) from exc
    return Sandbox


def _state_value(value: Any) -> str:
    raw = getattr(value, "value", value)
    text = str(raw or "").lower()
    if text in {"running", "paused"}:
        return text
    if text in {"killed", "stopped", "deleted", "terminated"}:
        return "deleted"
    if text in {"starting", "creating"}:
        return "creating"
    if text in {"pausing"}:
        return "pausing"
    return text or "unknown"


def _entry_type(value: Any) -> str:
    raw = getattr(value, "value", value)
    text = str(raw or "").lower()
    if text in {"dir", "directory"}:
        return "dir"
    if text in {"symlink", "link"}:
        return "symlink"
    return "file"


class E2BBackend:
    """Sandbox lifecycle and operations through the official E2B SDK."""

    name = "e2b"
    label = "E2B"
    api_key_env = "E2B_API_KEY"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        template: str | None = None,
        session_seconds: int | None = None,
        idle_timeout: int = 120,
        cpu_count: int | None = None,
        memory_mb: int | None = None,
        sandbox_cls: type | None = None,
        clock: Any = time.monotonic,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("E2B_API_KEY", "")
        self.template = template or os.getenv("E2B_TEMPLATE", "base").strip() or "base"
        self.idle_timeout = max(60, int(idle_timeout))
        self.session_seconds = min(
            MAX_SESSION_SECONDS,
            max(60, int(session_seconds or os.getenv("E2B_SESSION_SECONDS", DEFAULT_SESSION_SECONDS))),
        )
        self.cpu_count = cpu_count
        self.memory_mb = memory_mb
        self._sandbox_cls = sandbox_cls
        self._clock = clock
        self._lock = threading.RLock()
        self._history: dict[str, list[dict[str, Any]]] = {}
        self._background: dict[str, dict[str, Any]] = {}
        self._dirs: set[tuple[str, str]] = set()

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def sandbox_cls(self) -> type:
        if self._sandbox_cls is None:
            self._sandbox_cls = _load_sandbox_class()
        return self._sandbox_cls

    def _opts(self) -> dict[str, Any]:
        return {"api_key": self.api_key} if self.api_key else {}

    def _translate(self, exc: Exception) -> E2BError:
        name = type(exc).__name__
        status = 502
        code = "e2b_error"
        retryable = False
        if "Authentication" in name or "Unauthorized" in name:
            status, code = 401, "unauthorized"
        elif "NotFound" in name:
            status, code = 404, "not_found"
        elif "RateLimit" in name:
            status, code, retryable = 429, "rate_limited", True
        elif "Timeout" in name or "Unresponsive" in name:
            status, code, retryable = 408, "timeout", True
        elif "NotEnoughSpace" in name:
            status, code = 507, "no_space"
        message = str(exc)
        if self.api_key:
            message = message.replace(self.api_key, "[redacted]")
        return E2BError(message or name, status=status, code=code, retryable=retryable)

    @staticmethod
    def _info_value(info: Any, *names: str) -> Any:
        for name in names:
            if isinstance(info, dict):
                value = info.get(name)
            else:
                value = getattr(info, name, None)
            if value is not None:
                return value
        return None

    def _normalise(self, info: Any) -> dict[str, Any]:
        sandbox_id = self._info_value(info, "sandbox_id", "id")
        state = _state_value(self._info_value(info, "state"))
        cpu = self._info_value(info, "cpu_count")
        memory = self._info_value(info, "memory_mb")
        size = f"{cpu} vCPU / {memory} MB" if cpu and memory else "default"
        metadata = self._info_value(info, "metadata") or {}
        return {
            "id": sandbox_id,
            "state": state,
            "size": size,
            "metadata": metadata if isinstance(metadata, dict) else {},
            "started_at": self._info_value(info, "started_at"),
            "end_at": self._info_value(info, "end_at"),
            "ports": [],
        }

    def _find_info(self, sandbox_id: str) -> Any:
        # A direct lookup is consistent right after create(); the list endpoint
        # can lag by a few seconds, which used to look like a missing sandbox
        # and made every follow-up operation create another one.
        try:
            return self.sandbox_cls.get_info(str(sandbox_id), **self._opts())
        except (TypeError, AttributeError):
            pass
        except Exception as exc:
            raise self._translate(exc) from None
        try:
            paginator = self.sandbox_cls.list(limit=100, **self._opts())
            for _ in range(20):
                if not paginator.has_next:
                    break
                for info in paginator.next_items():
                    if str(self._info_value(info, "sandbox_id", "id") or "") == str(sandbox_id):
                        return info
        except Exception as exc:
            raise self._translate(exc) from None
        raise E2BError(f"E2B sandbox {sandbox_id} was not found", status=404, code="not_found")

    def _touch_seconds(self, timeout: int | None = None) -> int:
        wanted = max(self.idle_timeout, int(timeout or 0) + 60)
        return min(self.session_seconds, max(60, wanted))

    def _connect(self, sandbox_id: str, *, timeout: int | None = None) -> Any:
        seconds = self._touch_seconds(timeout)
        try:
            sandbox = self.sandbox_cls.connect(sandbox_id, timeout=seconds, **self._opts())
            sandbox.set_timeout(seconds)
            return sandbox
        except Exception as exc:
            raise self._translate(exc) from None

    # -- lifecycle --------------------------------------------------------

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
        del size, auto_pause, ports, wait
        ttl = max(3600, int(ttl_seconds or 7 * 24 * 3600))
        timeout = min(self.session_seconds, ttl)
        merged = {
            "managed_by": "freeagent",
            "freeagent": "1",
            **{str(k)[:64]: str(v)[:256] for k, v in (labels or {}).items()},
            **{str(k)[:64]: str(v)[:256] for k, v in (metadata or {}).items()},
        }
        if name:
            merged.setdefault("name", name[:64])
        kwargs: dict[str, Any] = {
            "template": template or self.template,
            "timeout": timeout,
            "metadata": merged,
            "lifecycle": {
                "on_timeout": "pause",
                "auto_resume": False,
                "paused_retention": ttl,
            },
            **self._opts(),
        }
        if self.cpu_count:
            kwargs["cpu_count"] = int(self.cpu_count)
        if self.memory_mb:
            kwargs["memory_mb"] = int(self.memory_mb)
        if idempotency_key:
            kwargs["idempotency_key"] = idempotency_key
        try:
            sandbox = self.sandbox_cls.create(**kwargs)
        except Exception as exc:
            raise self._translate(exc) from None
        try:
            info = sandbox.get_info()
        except Exception:
            # The sandbox exists and is billing; keep its id so the manager can
            # pause it even if the follow-up info call failed.
            result = {
                "id": getattr(sandbox, "sandbox_id", None) or getattr(sandbox, "id", None),
                "state": "running",
                "size": "default",
                "metadata": merged,
                "ports": [],
            }
        else:
            result = self._normalise(info)
        sandbox_id = str(result["id"] or "")
        self._ensure_dir(sandbox_id, sandbox, "/home/user/app")
        self._ensure_dir(sandbox_id, sandbox, "/home/user/.freeagent")
        result["sandbox_id"] = result["id"]
        return result

    def get_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        return self._normalise(self._find_info(sandbox_id))

    def resume_sandbox(self, sandbox_id: str, *, wait: bool = True) -> dict[str, Any]:
        del wait
        sandbox = self._connect(sandbox_id)
        try:
            info = sandbox.get_info()
        except Exception as exc:
            raise self._translate(exc) from None
        return self._normalise(info)

    def pause_sandbox(self, sandbox_id: str, *, wait: bool = True) -> dict[str, Any]:
        del wait
        info = self._find_info(sandbox_id)
        current = self._normalise(info)
        if current["state"] == "paused":
            return current
        sandbox = self._connect(sandbox_id)
        try:
            sandbox.pause()
            info = sandbox.get_info()
        except Exception as exc:
            raise self._translate(exc) from None
        return self._normalise(info)

    def delete_sandbox(self, sandbox_id: str) -> dict[str, Any]:
        try:
            info = self._find_info(sandbox_id)
        except E2BError as exc:
            if exc.status == 404:
                return {"id": sandbox_id, "state": "deleted"}
            raise
        if _state_value(self._info_value(info, "state")) == "deleted":
            return {"id": sandbox_id, "state": "deleted"}
        sandbox = self._connect(str(self._info_value(info, "sandbox_id", "id")))
        try:
            sandbox.kill()
        except Exception as exc:
            raise self._translate(exc) from None
        return {"id": sandbox_id, "state": "deleted"}

    # -- operations -------------------------------------------------------

    def exec(
        self,
        sandbox_id: str,
        *,
        command: str,
        cwd: str | None = None,
        timeout_seconds: int = 300,
        background: bool = False,
    ) -> ExecResult:
        sandbox = self._connect(
            sandbox_id,
            timeout=self.session_seconds if background else timeout_seconds,
        )
        started = self._clock()
        if cwd:
            self._ensure_dir(sandbox_id, sandbox, cwd)
        if background:
            return self._exec_background(sandbox, command, cwd=cwd)
        try:
            result = sandbox.commands.run(
                command,
                cwd=cwd,
                timeout=max(1, int(timeout_seconds)),
                request_timeout=max(30, int(timeout_seconds) + 30),
            )
        except Exception as exc:
            if type(exc).__name__ == "CommandExitException":
                return ExecResult(
                    command_id=f"cmd:{uuid.uuid4().hex[:12]}",
                    exit_code=getattr(exc, "exit_code", 1),
                    stdout=getattr(exc, "stdout", "") or "",
                    stderr=getattr(exc, "stderr", "") or "",
                    duration_ms=int((self._clock() - started) * 1000),
                )
            raise self._translate(exc) from None
        result_id = f"cmd:{uuid.uuid4().hex[:12]}"
        output = ExecResult(
            command_id=result_id,
            exit_code=getattr(result, "exit_code", None),
            stdout=getattr(result, "stdout", "") or "",
            stderr=getattr(result, "stderr", "") or "",
            duration_ms=int((self._clock() - started) * 1000),
        )
        self._remember(sandbox_id, output)
        return output

    def _exec_background(self, sandbox: Any, command: str, *, cwd: str | None) -> ExecResult:
        token = uuid.uuid4().hex[:12]
        log_path = f"{BACKGROUND_DIR}/{token}.log"
        pid_path = f"{BACKGROUND_DIR}/{token}.pid"
        wrapped = (
            f"mkdir -p {BACKGROUND_DIR}; "
            f"nohup sh -lc {shlex.quote(command)} > {shlex.quote(log_path)} 2>&1 & "
            f"echo $! | tee {shlex.quote(pid_path)}"
        )
        try:
            result = sandbox.commands.run(wrapped, cwd=cwd, timeout=30, request_timeout=60)
        except Exception as exc:
            raise self._translate(exc) from None
        pid = (getattr(result, "stdout", "") or "").strip().splitlines()[-1:] or [""]
        command_id = f"bg:{token}"
        info = {"command_id": command_id, "pid": pid[0], "log_path": log_path, "pid_path": pid_path}
        with self._lock:
            self._background[command_id] = info
            history = self._history.setdefault(sandbox.sandbox_id, [])
            history.insert(
                0,
                {
                    "command_id": command_id,
                    "exit_code": 0,
                    "stdout": pid[0],
                    "stderr": "",
                    "background": True,
                    "pid": pid[0],
                },
            )
            del history[20:]
        return ExecResult(
            command_id=command_id,
            exit_code=0,
            stdout=pid[0],
            background=True,
            raw=info,
        )

    def _ensure_dir(self, sandbox_id: str, sandbox: Any, path: str) -> None:
        if not path:
            return
        key = (str(sandbox_id), path)
        with self._lock:
            if key in self._dirs:
                return
        try:
            sandbox.files.make_dir(path)
        except Exception:
            return
        with self._lock:
            self._dirs.add(key)

    def write_file(
        self, sandbox_id: str, path: str, content: str | bytes, *, mode: str | None = None
    ) -> dict[str, Any]:
        del mode
        sandbox = self._connect(sandbox_id)
        parent = posixpath.dirname(path)
        if parent and parent != "/":
            self._ensure_dir(sandbox_id, sandbox, parent)
        try:
            sandbox.files.write(path, content)
        except Exception as exc:
            raise self._translate(exc) from None
        size = len(content.encode("utf-8")) if isinstance(content, str) else len(content)
        return {"ok": True, "path": path, "size": size}

    def read_file(self, sandbox_id: str, path: str) -> bytes:
        sandbox = self._connect(sandbox_id)
        try:
            data = sandbox.files.read(path, format="bytes")
        except Exception as exc:
            raise self._translate(exc) from None
        return data.encode("utf-8") if isinstance(data, str) else bytes(data)

    def list_files(
        self, sandbox_id: str, path: str = "/home/user", *, recursive: bool = False
    ) -> list[dict[str, Any]]:
        sandbox = self._connect(sandbox_id)
        try:
            entries = sandbox.files.list(path, depth=20 if recursive else 1)
        except Exception as exc:
            raise self._translate(exc) from None
        result: list[dict[str, Any]] = []
        for entry in entries:
            result.append(
                {
                    "name": getattr(entry, "name", ""),
                    "path": getattr(entry, "path", ""),
                    "type": _entry_type(getattr(entry, "type", None)),
                    "size": getattr(entry, "size", 0),
                    "mode": getattr(entry, "mode", 0),
                }
            )
        return result

    def expose_port(self, sandbox_id: str, port: int, *, visibility: str = "public") -> dict[str, Any]:
        del visibility
        sandbox = self._connect(sandbox_id)
        try:
            host = sandbox.get_host(int(port))
        except Exception as exc:
            raise self._translate(exc) from None
        url = str(host)
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        return {"port": int(port), "url": url, "visibility": "public"}

    # -- history and reporting -------------------------------------------

    def _remember(self, sandbox_id: str, result: ExecResult) -> None:
        with self._lock:
            history = self._history.setdefault(sandbox_id, [])
            history.insert(0, {"command_id": result.command_id, **result.to_dict()})
            del history[20:]

    def commands(self, sandbox_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history.get(sandbox_id, [])[:limit])

    def get_command(self, sandbox_id: str, command_id: str) -> dict[str, Any]:
        if command_id.startswith("cmd:"):
            with self._lock:
                for entry in self._history.get(sandbox_id, []):
                    if entry.get("command_id") == command_id:
                        return entry
            return {"command_id": command_id, "error": "not found in this process"}
        with self._lock:
            info = self._background.get(command_id)
        if not info:
            return {"command_id": command_id, "error": "not found in this process"}
        sandbox = self._connect(sandbox_id)
        pid = str(info.get("pid") or "")
        try:
            alive = sandbox.commands.run(f"kill -0 {shlex.quote(pid)}", timeout=10)
            running = getattr(alive, "exit_code", 1) == 0
        except Exception:
            running = False
        try:
            tail = sandbox.commands.run(
                f"tail -n 200 {shlex.quote(str(info.get('log_path') or ''))}",
                timeout=15,
            )
            output = getattr(tail, "stdout", "") or ""
        except Exception as exc:
            raise self._translate(exc) from None
        return {
            "command_id": command_id,
            "pid": pid,
            "running": running,
            "log_path": info.get("log_path"),
            "output": output,
        }

    def usage(self, **params: Any) -> dict[str, Any]:
        del params
        return {
            "provider": "e2b",
            "note": "E2B does not expose account usage through the sandbox SDK; the local meter is authoritative.",
        }

    def limits(self) -> dict[str, Any]:
        return {
            "provider": "e2b",
            "plan": None,
            "free_hours_remaining": None,
            "can_create": True,
        }

    def account(self) -> dict[str, Any]:
        try:
            paginator = self.sandbox_cls.list(limit=1, **self._opts())
            if paginator.has_next:
                paginator.next_items()
        except Exception as exc:
            raise self._translate(exc) from None
        return {
            "provider": "e2b",
            "configured": True,
            "note": "API key accepted. E2B usage is tracked locally; paused sandboxes stop billing.",
        }

    def set_spend_limit(self, monthly_limit_usd: float, *, on_limit: str = "pause_running") -> dict[str, Any]:
        del monthly_limit_usd, on_limit
        return {"ok": True, "skipped": True, "detail": "E2B spend limits are managed in the E2B dashboard"}
