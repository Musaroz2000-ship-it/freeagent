"""Project-scoped cloud computer: create, wake, run, sync, pause.

One sandbox per project. The sandbox id and the provider name live in the
project's ``.freeagent/cloud.json`` so a restart, a new Telegram message or a
web reload reuses the same machine instead of creating (and paying for) another
one. Switching providers discards the old id instead of addressing it with the
wrong backend.
"""

from __future__ import annotations

import json
import os
import posixpath
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..safefs import DIR, FILE, SafePathError, SafeRoot
from .backends import CloudBackend, TaskCloudBackend
from .budget import CloudBudget
from .client import ExecResult, TaskCloudClient
from .errors import CloudError

APP_DIR = "/home/user/app"
HOME_DIR = "/home/user"
BOOTSTRAP_MARKER = f"{HOME_DIR}/.freeagent/bootstrap-v1"

BOOTSTRAP_SCRIPT = """\
export DEBIAN_FRONTEND=noninteractive
need=""
command -v git >/dev/null 2>&1 || need="$need git curl ca-certificates"
command -v python3 >/dev/null 2>&1 || need="$need python3 python3-pip python3-venv"
if [ -n "$need" ]; then
  sudo apt-get update -qq && sudo apt-get install -y -qq $need
fi
if ! command -v node >/dev/null 2>&1; then
  curl -fsSL https://deb.nodesource.com/setup_20.x -o /tmp/nodesource.sh \
    && sudo bash /tmp/nodesource.sh >/dev/null \
    && sudo apt-get install -y -qq nodejs
fi
command -v docker >/dev/null 2>&1 || sudo apt-get install -y -qq docker.io || true
mkdir -p /home/user/app /home/user/.freeagent
touch /home/user/.freeagent/bootstrap-v1
echo "bootstrap ok: $(python3 --version 2>&1) | node $(node --version 2>&1) | git $(git --version 2>&1)"
"""

EXCLUDED_DIRS = {
    ".git", ".freeagent", "node_modules", "__pycache__", ".venv", "venv",
    "dist", "build", ".next", ".cache", ".tmp", ".pytest_cache",
}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".log", ".sqlite", ".db", ".lock"}


@dataclass
class CloudConfig:
    template: str = "base"
    size: str = "default"
    app_dir: str = APP_DIR
    idle_timeout: int = 120
    ttl_seconds: int = 7 * 24 * 3600
    max_sync_files: int = 500
    max_sync_bytes: int = 20 * 1024 * 1024
    max_file_bytes: int = 1024 * 1024
    bootstrap: bool = True
    probe_preview: bool = True
    spend_limit_usd: float | None = None


def safe_remote_path(path: str, *, root: str = HOME_DIR) -> str:
    """Normalise a remote path and refuse escapes from the sandbox home."""
    if not path:
        path = "."
    if path.startswith("~"):
        path = HOME_DIR + path[1:]
    absolute = path if path.startswith("/") else posixpath.join(root, path)
    normalised = posixpath.normpath(absolute)
    if normalised != root and not normalised.startswith(root + "/"):
        raise ValueError(f"remote path {path!r} escapes {root}")
    return normalised


class CloudComputer:
    """Lifecycle and operations for one project's cloud VM."""

    def __init__(
        self,
        client: CloudBackend | TaskCloudClient,
        budget: CloudBudget,
        state_path: str | Path,
        *,
        project_id: str = "",
        config: CloudConfig | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.backend = TaskCloudBackend(client) if isinstance(client, TaskCloudClient) else client
        self.budget = budget
        self.state_path = Path(state_path)
        self.project_id = project_id
        self.config = config or CloudConfig()
        self.on_event = on_event
        self._clock = clock
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {
            "sandbox_id": None,
            "state": None,
            "previews": {},
            "created_at": None,
            "bootstrap_at": None,
            "provider": self.backend.name,
        }
        self._load()

    # -- persistence ------------------------------------------------------

    def _load(self) -> None:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                # State files written before the provider field existed belong
                # to TaskCloud, the only backend at that time.
                saved_provider = data.get("provider") or "taskcloud"
                if saved_provider != self.backend.name:
                    data = {
                        "provider": self.backend.name,
                        "created_at": data.get("created_at"),
                    }
                self._state.update(data)
                self._state["provider"] = self.backend.name
        except (OSError, json.JSONDecodeError):
            pass

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._state, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError:
            pass

    def _emit(self, kind: str, **payload: Any) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event({"kind": kind, "cloud": True, **payload})
        except Exception:
            pass

    # -- lifecycle --------------------------------------------------------

    def _refresh_limits(self, *, force: bool = False) -> None:
        if not force and not self.budget.limits_due():
            return
        try:
            limits = self.backend.limits()
        except CloudError as exc:
            self.budget.record_provider_error(exc)
            raise
        self.budget.refresh_limits(limits, force=True)

    def ensure_running(self) -> dict[str, Any]:
        with self._lock:
            self._refresh_limits(force=True)
            self.budget.check(starting=True)
            sandbox = self._current()
            if sandbox:
                state = str(sandbox.get("state") or "")
                if state == "running":
                    self.budget.note_running(str(sandbox.get("id") or self._state.get("sandbox_id")))
                    self._remember(sandbox)
                    return sandbox
                if state in {"creating", "resuming"}:
                    sandbox = self._wait_state(str(sandbox.get("id")), {"running"}, 90)
                    self.budget.note_running(str(sandbox.get("id")))
                    self._remember(sandbox)
                    return sandbox
                if state == "pausing":
                    self._wait_state(str(sandbox.get("id")), {"paused"}, 90)
                    state = "paused"
                if state == "paused":
                    self._emit("cloud_resume", sandbox_id=sandbox.get("id"))
                    resumed = self.backend.resume_sandbox(str(sandbox.get("id")))
                    if not resumed or not resumed.get("state"):
                        resumed = self._wait_state(str(sandbox.get("id")), {"running"}, 90)
                    self.budget.note_running(str(resumed.get("id") or sandbox.get("id")))
                    self._remember(resumed)
                    return resumed
                if state in {"error", "deleted", "deleting"}:
                    self._emit("cloud_recreate", sandbox_id=sandbox.get("id"), state=state)
                    self._state["sandbox_id"] = None
                    self._state["previews"] = {}
                    self._save()
            return self._create()

    def _current(self) -> dict[str, Any] | None:
        sandbox_id = self._state.get("sandbox_id")
        if not sandbox_id:
            return None
        try:
            return self.backend.get_sandbox(str(sandbox_id))
        except CloudError as exc:
            if exc.status == 404:
                self._state["sandbox_id"] = None
                self._state["state"] = "deleted"
                self._state["previews"] = {}
                self._save()
                return None
            raise

    def _create(self) -> dict[str, Any]:
        self.budget.check(starting=True)
        self._emit("cloud_create", project=self.project_id)
        labels = {"app": "free-agents"}
        if self.project_id:
            labels["project"] = self.project_id[:60]
        sandbox = self.backend.create_sandbox(
            template=self.config.template,
            size=self.config.size,
            name=f"freeagent-{self.project_id or 'project'}"[:120],
            auto_pause={"enabled": True, "idle_timeout_seconds": int(self.config.idle_timeout)},
            ttl_seconds=self.config.ttl_seconds,
            labels=labels,
            metadata={"managed_by": "freeagent", "project": self.project_id},
        )
        if self.config.spend_limit_usd is not None:
            try:
                self.backend.set_spend_limit(self.config.spend_limit_usd)
            except CloudError:
                pass
        self._remember(sandbox, created=True)
        self.budget.note_running(str(sandbox.get("id") or ""))
        self._emit("cloud_ready", sandbox_id=sandbox.get("id"), state=sandbox.get("state"))
        if self.config.bootstrap:
            self.bootstrap()
        return sandbox

    def _remember(self, sandbox: dict[str, Any], *, created: bool = False) -> None:
        sandbox_id = sandbox.get("id") or self._state.get("sandbox_id")
        self._state["sandbox_id"] = sandbox_id
        self._state["state"] = sandbox.get("state") or self._state.get("state")
        self._state["last_seen_at"] = self._clock()
        self._state["provider"] = self.backend.name
        if created or not self._state.get("created_at"):
            self._state["created_at"] = self._clock()
        for port in sandbox.get("ports") or []:
            if isinstance(port, dict) and port.get("port") and port.get("url"):
                self._state.setdefault("previews", {})[str(port["port"])] = port["url"]
        self._save()

    def _wait_state(self, sandbox_id: str, states: set[str], timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        sandbox: dict[str, Any] = {}
        while time.monotonic() < deadline:
            sandbox = self.backend.get_sandbox(sandbox_id)
            if str(sandbox.get("state")) in states:
                return sandbox
            time.sleep(0.5)
        return sandbox

    def bootstrap(self, *, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not force and self._state.get("bootstrap_at"):
                return {"ok": True, "skipped": True, "detail": "already bootstrapped"}
            sandbox = self.ensure_running()
            result = self.backend.exec(
                str(sandbox.get("id")),
                command=BOOTSTRAP_SCRIPT,
                cwd=HOME_DIR,
                timeout_seconds=600,
            )
            self.budget.note_running(str(sandbox.get("id")))
            if result.ok:
                self._state["bootstrap_at"] = self._clock()
                self._save()
                self._emit("cloud_bootstrap", ok=True)
            else:
                self._emit("cloud_bootstrap", ok=False, detail=result.output[-500:])
            return {"ok": result.ok, **result.to_dict()}

    def pause(self) -> dict[str, Any]:
        with self._lock:
            sandbox_id = self._state.get("sandbox_id")
            if not sandbox_id:
                return {"ok": True, "state": "absent"}
            try:
                sandbox = self.backend.pause_sandbox(str(sandbox_id))
            finally:
                self.budget.note_paused()
            self._remember(sandbox)
            self._emit("cloud_pause", sandbox_id=sandbox_id)
            return {"ok": True, "state": sandbox.get("state", "pausing"), "sandbox_id": sandbox_id}

    def delete(self) -> dict[str, Any]:
        with self._lock:
            sandbox_id = self._state.get("sandbox_id")
            if not sandbox_id:
                return {"ok": True, "state": "absent"}
            try:
                self.backend.delete_sandbox(str(sandbox_id))
            finally:
                self.budget.note_paused()
            self._state.update({"sandbox_id": None, "state": "deleted", "previews": {}})
            self._save()
            return {"ok": True, "state": "deleted"}

    # -- operations -------------------------------------------------------

    def exec(
        self,
        command: str,
        *,
        cwd: str | None = None,
        timeout_seconds: int = 300,
        background: bool = False,
    ) -> ExecResult:
        sandbox = self.ensure_running()
        self.budget.check(starting=False)
        remote_cwd = safe_remote_path(cwd or self.config.app_dir)
        self._emit("cloud_exec", command=command[:300], cwd=remote_cwd)
        try:
            result = self.backend.exec(
                str(sandbox.get("id")),
                command=command,
                cwd=remote_cwd,
                timeout_seconds=timeout_seconds,
                background=background,
            )
        except CloudError as exc:
            self.budget.record_provider_error(exc)
            raise
        self.budget.note_running(str(sandbox.get("id")))
        self._emit(
            "cloud_exec_done",
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
            background=background,
        )
        return result

    def write_file(self, path: str, content: str | bytes) -> dict[str, Any]:
        sandbox = self.ensure_running()
        remote = safe_remote_path(path, root=self.config.app_dir)
        self.backend.write_file(str(sandbox.get("id")), remote, content)
        self.budget.note_running(str(sandbox.get("id")))
        size = len(content.encode("utf-8")) if isinstance(content, str) else len(content)
        self._emit("cloud_file", action="write", path=remote, size=size)
        return {"ok": True, "path": remote, "size": size}

    def read_file(self, path: str) -> str:
        sandbox = self.ensure_running()
        remote = safe_remote_path(path, root=self.config.app_dir)
        raw = self.backend.read_file(str(sandbox.get("id")), remote)
        self.budget.note_running(str(sandbox.get("id")))
        return raw.decode("utf-8", errors="replace")

    def read_bytes(self, path: str, *, max_bytes: int = 8 * 1024 * 1024) -> bytes:
        """Read any file under the sandbox home as bytes (``read_file`` is text-only)."""
        sandbox = self.ensure_running()
        self.budget.check(starting=False)
        remote = safe_remote_path(path)
        raw = self.backend.read_file(str(sandbox.get("id")), remote)
        self.budget.note_running(str(sandbox.get("id")))
        if len(raw) > max_bytes:
            raise ValueError(f"{remote} is larger than {max_bytes} bytes")
        return raw

    def list_files(self, path: str = ".", *, recursive: bool = False) -> list[dict[str, Any]]:
        sandbox = self.ensure_running()
        remote = safe_remote_path(path, root=self.config.app_dir)
        entries = self.backend.list_files(str(sandbox.get("id")), remote, recursive=recursive)
        self.budget.note_running(str(sandbox.get("id")))
        return entries

    def logs(self, command_id: str | None = None) -> Any:
        sandbox = self.ensure_running()
        if command_id:
            info: Any = self.backend.get_command(str(sandbox.get("id")), command_id)
        else:
            info = self.backend.commands(str(sandbox.get("id")))
        self.budget.note_running(str(sandbox.get("id")))
        return info

    def expose_port(self, port: int, *, visibility: str = "public") -> dict[str, Any]:
        sandbox = self.ensure_running()
        info = self.backend.expose_port(str(sandbox.get("id")), int(port), visibility=visibility)
        url = str(info.get("url") or "")
        if url:
            self._state.setdefault("previews", {})[str(port)] = url
            self._save()
        self._emit("cloud_port", port=port, url=url)
        return {"port": int(port), "url": url, "visibility": info.get("visibility", visibility)}

    def start_server(
        self,
        command: str,
        port: int,
        *,
        cwd: str | None = None,
        probe: bool = True,
        probe_timeout: float = 20.0,
    ) -> dict[str, Any]:
        result = self.exec(command, cwd=cwd, background=True, timeout_seconds=600)
        info = self.expose_port(port)
        info["command_id"] = result.command_id
        info["reachable"] = (
            self._probe(info.get("url", ""), probe_timeout) if probe and self.config.probe_preview else None
        )
        return info

    @staticmethod
    def _probe(url: str, timeout: float) -> bool | None:
        if not url:
            return None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=5) as response:
                    if response.status < 500:
                        return True
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(1.0)
        return False

    # -- workspace sync ---------------------------------------------------

    def sync_from_local(self, local_root: str | Path, *, remote_dir: str | None = None) -> dict[str, Any]:
        remote_root = safe_remote_path(remote_dir or self.config.app_dir)
        payload: list[tuple[str, bytes]] = []
        skipped: list[str] = []
        total = 0
        with SafeRoot(local_root) as root:
            for entry in root.walk(skip_dirs=EXCLUDED_DIRS):
                if entry.kind == DIR:
                    continue
                if entry.kind != FILE:
                    skipped.append(f"{entry.path} ({entry.kind})")
                    continue
                if Path(entry.path).suffix in EXCLUDED_SUFFIXES:
                    continue
                if len(payload) >= self.config.max_sync_files:
                    skipped.append(f"file limit {self.config.max_sync_files}")
                    break
                try:
                    data = root.read_bytes(entry.path)
                except (SafePathError, OSError):
                    skipped.append(f"{entry.path} (unreadable)")
                    continue
                if len(data) > self.config.max_file_bytes:
                    skipped.append(f"{entry.path} ({len(data)} bytes)")
                    continue
                if total + len(data) > self.config.max_sync_bytes:
                    skipped.append(f"total size limit {self.config.max_sync_bytes}")
                    break
                payload.append((entry.path, data))
                total += len(data)
        # Nothing leaves the machine until every file has been read safely.
        sandbox = self.ensure_running()
        uploaded = 0
        for relative, data in payload:
            remote = safe_remote_path(posixpath.join(remote_root, relative))
            self.backend.write_file(str(sandbox.get("id")), remote, data)
            uploaded += 1
        self.budget.note_running(str(sandbox.get("id")))
        self._emit("cloud_sync", files=uploaded, bytes=total)
        return {
            "ok": True,
            "files": uploaded,
            "bytes": total,
            "remote_dir": remote_root,
            "skipped": skipped[:10],
        }

    def pull_to_local(self, remote_dir: str, local_root: str | Path, *, recursive: bool = True) -> dict[str, Any]:
        sandbox = self.ensure_running()
        remote_root = safe_remote_path(remote_dir)
        root = Path(local_root).resolve()
        entries = self.backend.list_files(str(sandbox.get("id")), remote_root, recursive=recursive)
        pulled = 0
        skipped: list[str] = []
        for entry in entries:
            if entry.get("type") != "file":
                continue
            if pulled >= self.config.max_sync_files:
                skipped.append("file limit")
                break
            remote_path = str(entry.get("path") or "")
            if not remote_path.startswith(remote_root.rstrip("/") + "/"):
                continue
            relative = remote_path[len(remote_root.rstrip("/")) + 1 :]
            if any(part in EXCLUDED_DIRS for part in Path(relative).parts):
                continue
            size = int(entry.get("size") or 0)
            if size > self.config.max_file_bytes:
                skipped.append(f"{relative} ({size} bytes)")
                continue
            target = (root / relative).resolve()
            if target != root and root not in target.parents:
                continue
            raw = self.backend.read_file(str(sandbox.get("id")), remote_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
            pulled += 1
        self.budget.note_running(str(sandbox.get("id")))
        return {"ok": True, "files": pulled, "local_dir": str(root), "skipped": skipped[:10]}

    # -- reporting --------------------------------------------------------

    def status(self, *, refresh_usage: bool = False) -> dict[str, Any]:
        sandbox: dict[str, Any] | None = None
        error: str | None = None
        sandbox_id = self._state.get("sandbox_id")
        if sandbox_id:
            try:
                sandbox = self.backend.get_sandbox(str(sandbox_id))
            except CloudError as exc:
                error = str(exc)
        if sandbox:
            self._remember(sandbox)
        usage = None
        if refresh_usage:
            try:
                usage = self.backend.usage()
            except CloudError as exc:
                error = error or str(exc)
        return {
            "enabled": True,
            "provider": self.backend.name,
            "sandbox_id": (sandbox or {}).get("id") or sandbox_id,
            "state": (sandbox or {}).get("state") or self._state.get("state"),
            "size": (sandbox or {}).get("size") or self.config.size,
            "app_dir": self.config.app_dir,
            "previews": dict(self._state.get("previews") or {}),
            "bootstrap_at": self._state.get("bootstrap_at"),
            "budget": self.budget.summary(),
            "usage": usage,
            "error": error,
        }

    def previews(self) -> dict[str, str]:
        return dict(self._state.get("previews") or {})
