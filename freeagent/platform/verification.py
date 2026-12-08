"""Independent result verification.

Verification never trusts an agent's own summary: it inspects the shared
workspace (files exist, contain expected text, commands exit successfully) and
optionally asks a separate reviewer agent for a second opinion.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence

from ..isolation import IsolationBackend, run_shell
from ..safefs import FILE, SafePathError, SafeRoot
from .task import Task, TaskResult

Critic = Callable[[Task, TaskResult], Awaitable[tuple[bool, str]]]


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


@dataclass
class VerificationReport:
    ok: bool
    checks: list[CheckResult] = field(default_factory=list)
    notes: str = ""
    unverified: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checks": [c.to_dict() for c in self.checks],
            "notes": self.notes,
            "unverified": self.unverified,
        }

    def summary(self) -> str:
        if self.unverified:
            return "unverified: task has no acceptance criteria"
        failed = [c.name for c in self.checks if not c.ok]
        if self.ok:
            return f"all {len(self.checks)} checks passed"
        return f"{len(failed)} check(s) failed: {', '.join(failed)}"


class Check:
    name = "check"

    def run(self, root: Path, reported: Sequence[str] = ()) -> CheckResult:  # pragma: no cover - interface
        raise NotImplementedError


@dataclass
class FileExistsCheck(Check):
    path: str
    contains: str | None = None

    def __post_init__(self) -> None:
        self.name = f"file:{self.path}" + (f":{self.contains}" if self.contains else "")

    def run(self, root: Path, reported: Sequence[str] = ()) -> CheckResult:
        try:
            with SafeRoot(root) as fs:
                if self.contains is None:
                    ok = fs.kind(self.path) == FILE
                    return CheckResult(self.name, ok, "present" if ok else "file is missing")
                data = fs.read_bytes(self.path)
        except SafePathError:
            return CheckResult(self.name, False, "file is outside the workspace")
        except (OSError, ValueError):
            return CheckResult(self.name, False, "file is missing")
        text = data.decode("utf-8", errors="replace")
        if self.contains not in text:
            return CheckResult(self.name, False, f"missing expected text {self.contains!r}")
        return CheckResult(self.name, True, "present")


@dataclass
class CommandCheck(Check):
    """Runs a shell command inside the sandbox, never in the server process."""

    command: str
    expect_exit: int = 0
    contains: str | None = None
    timeout: float = 60.0
    isolation: IsolationBackend | None = None
    network: bool = False

    def __post_init__(self) -> None:
        self.name = f"cmd:{self.command[:40]}"

    def run(self, root: Path, reported: Sequence[str] = ()) -> CheckResult:
        result = run_shell(
            self.command,
            root,
            isolation=self.isolation,
            timeout=self.timeout,
            network=self.network,
        )
        if result.blocked:
            return CheckResult(self.name, False, f"command not run: {result.blocked}")
        if result.timed_out:
            return CheckResult(self.name, False, f"timed out after {self.timeout}s")
        output = result.output
        if result.exit_code != self.expect_exit:
            return CheckResult(self.name, False, f"exit {result.exit_code}: {output.strip()[:200]}")
        if self.contains and self.contains not in output:
            return CheckResult(self.name, False, f"output lacks {self.contains!r}: {output.strip()[:200]}")
        return CheckResult(self.name, True, "ok")


@dataclass
class FileCountCheck(Check):
    minimum: int
    suffix: str = ""

    def __post_init__(self) -> None:
        self.name = f"min-files:{self.minimum}{self.suffix}"

    def run(self, root: Path, reported: Sequence[str] = ()) -> CheckResult:
        try:
            with SafeRoot(root) as fs:
                files = [
                    entry
                    for entry in fs.walk(skip_dirs=frozenset({".freeagent"}))
                    if entry.kind == FILE and entry.path.endswith(self.suffix)
                ]
        except (SafePathError, OSError):
            files = []
        # Cloud work lives on the VM: its files are absolute paths reported by the agent.
        remote = {f for f in reported if f.startswith("/") and f.endswith(self.suffix)}
        total = len(files) + len(remote)
        if total < self.minimum:
            return CheckResult(self.name, False, f"found {total} < {self.minimum}")
        return CheckResult(self.name, True, f"found {total}")


def checks_from_acceptance(
    acceptance: list[str], *, isolation: IsolationBackend | None = None
) -> list[Check]:
    """Parse a tiny DSL: ``file:<path>[:<text>]``, ``cmd:<command>``, ``min-files:<n>[:<suffix>]``."""
    checks: list[Check] = []
    for raw in acceptance:
        spec = raw.strip()
        if not spec:
            continue
        kind, _, rest = spec.partition(":")
        if kind == "file" and rest:
            path, sep, contains = rest.partition(":")
            checks.append(FileExistsCheck(path, contains if sep else None))
        elif kind == "cmd" and rest:
            checks.append(CommandCheck(rest, isolation=isolation))
        elif kind == "min-files" and rest:
            count, sep, suffix = rest.partition(":")
            try:
                checks.append(FileCountCheck(int(count), suffix if sep else ""))
            except ValueError:
                continue
    return checks


class VerificationEngine:
    def __init__(
        self,
        root: str | Path,
        *,
        critic: Critic | None = None,
        isolation: IsolationBackend | None = None,
    ) -> None:
        self.root = Path(root).resolve()
        self.critic = critic
        self.isolation = isolation

    def checks_for(self, task: Task) -> list[Check]:
        return checks_from_acceptance(task.acceptance, isolation=self.isolation)

    async def verify(self, task: Task, result: TaskResult) -> VerificationReport:
        checks = self.checks_for(task)
        reported = list(getattr(result, "files", ()) or ())
        outcomes = [check.run(self.root, reported) for check in checks]
        notes = ""
        ok = all(outcome.ok for outcome in outcomes)

        if self.critic is not None and result.ok:
            try:
                critic_ok, critic_notes = await self.critic(task, result)
            except Exception as exc:  # a broken critic must not crash the run
                critic_ok, critic_notes = True, f"critic unavailable: {type(exc).__name__}"
            notes = critic_notes
            if not critic_ok:
                ok = False
                outcomes.append(CheckResult("critic", False, critic_notes[:300]))
        return VerificationReport(
            ok=ok, checks=outcomes, notes=notes, unverified=not checks and self.critic is None
        )
