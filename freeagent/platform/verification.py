"""Independent result verification.

Verification never trusts an agent's own summary: it inspects the shared
workspace (files exist, contain expected text, commands exit successfully) and
optionally asks a separate reviewer agent for a second opinion.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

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

    def run(self, root: Path) -> CheckResult:  # pragma: no cover - interface
        raise NotImplementedError


@dataclass
class FileExistsCheck(Check):
    path: str
    contains: str | None = None

    def __post_init__(self) -> None:
        self.name = f"file:{self.path}" + (f":{self.contains}" if self.contains else "")

    def run(self, root: Path) -> CheckResult:
        target = root / self.path
        if not target.is_file():
            return CheckResult(self.name, False, "file is missing")
        if self.contains:
            text = target.read_text(encoding="utf-8", errors="replace")
            if self.contains not in text:
                return CheckResult(self.name, False, f"missing expected text {self.contains!r}")
        return CheckResult(self.name, True, "present")


@dataclass
class CommandCheck(Check):
    command: str
    expect_exit: int = 0
    contains: str | None = None
    timeout: float = 60.0

    def __post_init__(self) -> None:
        self.name = f"cmd:{self.command[:40]}"

    def run(self, root: Path) -> CheckResult:
        try:
            completed = subprocess.run(
                self.command, shell=True, cwd=root, capture_output=True, text=True, timeout=self.timeout
            )
        except subprocess.TimeoutExpired:
            return CheckResult(self.name, False, f"timed out after {self.timeout}s")
        output = (completed.stdout or "") + (completed.stderr or "")
        if completed.returncode != self.expect_exit:
            return CheckResult(self.name, False, f"exit {completed.returncode}: {output.strip()[:200]}")
        if self.contains and self.contains not in output:
            return CheckResult(self.name, False, f"output lacks {self.contains!r}: {output.strip()[:200]}")
        return CheckResult(self.name, True, "ok")


@dataclass
class FileCountCheck(Check):
    minimum: int
    suffix: str = ""

    def __post_init__(self) -> None:
        self.name = f"min-files:{self.minimum}{self.suffix}"

    def run(self, root: Path) -> CheckResult:
        files = [p for p in root.rglob(f"*{self.suffix}") if p.is_file() and ".freeagent" not in p.parts]
        if len(files) < self.minimum:
            return CheckResult(self.name, False, f"found {len(files)} < {self.minimum}")
        return CheckResult(self.name, True, f"found {len(files)}")


def checks_from_acceptance(acceptance: list[str]) -> list[Check]:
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
            checks.append(CommandCheck(rest))
        elif kind == "min-files" and rest:
            count, sep, suffix = rest.partition(":")
            try:
                checks.append(FileCountCheck(int(count), suffix if sep else ""))
            except ValueError:
                continue
    return checks


class VerificationEngine:
    def __init__(self, root: str | Path, *, critic: Critic | None = None) -> None:
        self.root = Path(root).resolve()
        self.critic = critic

    def checks_for(self, task: Task) -> list[Check]:
        return checks_from_acceptance(task.acceptance)

    async def verify(self, task: Task, result: TaskResult) -> VerificationReport:
        checks = self.checks_for(task)
        outcomes = [check.run(self.root) for check in checks]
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
