"""The agent loop: request -> analyse -> call tool -> feed result -> next step."""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .client import OpenRouterClient
from .safety import redact
from .tools import Workspace

logger = logging.getLogger("freeagent.mini")

SYSTEM_PROMPT = """\
You are freeagent, a coding agent working inside a sandboxed workspace.

Rules:
- Act by calling tools. Do not claim a result you have not produced.
- Verify your work: after writing code, run it with run_command and read the output.
- Use relative paths only. Never try to leave the workspace.
- When the task is done, reply with a short summary and the command to run it.
- Never invent file contents you did not write or read.
"""

FILE_TOOLS = ("write_file", "edit_file")


@dataclass
class Step:
    index: int
    assistant_text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_results: list[dict[str, str]] = field(default_factory=list)
    cost_usd: float = 0.0


@dataclass
class RunResult:
    ok: bool
    reason: str
    final_text: str
    steps: int
    cost_usd: float
    transcript_path: str | None
    files_touched: list[str]
    step_log: list[Step] = field(default_factory=list)


class AgentLoop:
    """Bounded tool-calling loop with anti-stall guards."""

    def __init__(
        self,
        client: OpenRouterClient,
        workspace: Workspace,
        *,
        max_steps: int = 12,
        max_repeats: int = 3,
        max_tool_errors: int = 8,
        max_seconds: float = 900.0,
        run_dir: str | Path | None = None,
    ):
        self.client = client
        self.workspace = workspace
        self.max_steps = max_steps
        self.max_repeats = max_repeats
        self.max_tool_errors = max_tool_errors
        self.max_seconds = max_seconds
        self.run_dir = Path(run_dir) if run_dir else None
        self._clock = time.monotonic

    def run(self, task: str) -> RunResult:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": task},
        ]
        steps: list[Step] = []
        signatures: Counter[str] = Counter()
        files_touched: list[str] = []
        cost = 0.0
        tool_errors = 0
        started = self._clock()

        for index in range(1, self.max_steps + 1):
            if self._clock() - started > self.max_seconds:
                return self._finish(False, "timeout", "Run exceeded the wall-clock limit.", messages, steps, cost, files_touched)

            result = self.client.chat(messages, tools=self.workspace.schemas())
            cost += result.cost_usd
            message = result.message
            assistant_text = message.get("content") or ""
            tool_calls = message.get("tool_calls") or []

            step = Step(index=index, assistant_text=assistant_text, tool_calls=tool_calls, cost_usd=result.cost_usd)
            steps.append(step)
            logger.info(f"step {index}: {len(tool_calls)} tool call(s), cost ${result.cost_usd:.4f}")
            if assistant_text.strip():
                logger.info(f"  thought: {redact(assistant_text.strip())[:300]}")

            assistant_message: dict[str, Any] = {"role": "assistant", "content": assistant_text}
            if tool_calls:
                assistant_message["tool_calls"] = tool_calls
            messages.append(assistant_message)

            if not tool_calls:
                return self._finish(True, "completed", assistant_text, messages, steps, cost, files_touched)

            for call in tool_calls:
                name, arguments, raw_error = self._read_call(call)
                signature = f"{name}:{json.dumps(arguments, sort_keys=True)}"
                signatures[signature] += 1
                if signatures[signature] > self.max_repeats:
                    return self._finish(
                        False,
                        "repeated_tool_call",
                        f"Stopped: identical call {name} repeated {signatures[signature]} times.",
                        messages,
                        steps,
                        cost,
                        files_touched,
                    )

                output = raw_error or self.workspace.dispatch(name, arguments)
                if output.startswith("ERROR:"):
                    tool_errors += 1
                if name in FILE_TOOLS and not output.startswith("ERROR:"):
                    files_touched.append(str(arguments.get("path", "")))

                logger.info(f"  -> {name}({redact(json.dumps(arguments))[:200]})")
                logger.info(f"     {redact(output)[:400]}")

                step.tool_results.append({"tool": name, "output": redact(output)})
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": output})

            if tool_errors > self.max_tool_errors:
                return self._finish(False, "too_many_tool_errors", "Stopped after repeated tool failures.", messages, steps, cost, files_touched)

        return self._finish(False, "max_steps", f"Stopped after {self.max_steps} steps.", messages, steps, cost, files_touched)

    @staticmethod
    def _read_call(call: dict[str, Any]) -> tuple[str, dict[str, Any], str | None]:
        function = call.get("function") or {}
        name = function.get("name") or ""
        raw = function.get("arguments") or "{}"
        try:
            arguments = json.loads(raw)
            if not isinstance(arguments, dict):
                raise ValueError("arguments must be a JSON object")
        except (json.JSONDecodeError, ValueError) as exc:
            return name, {}, f"ERROR: invalid JSON arguments ({exc})"
        return name, arguments, None

    def _finish(
        self,
        ok: bool,
        reason: str,
        final_text: str,
        messages: list[dict[str, Any]],
        steps: list[Step],
        cost: float,
        files_touched: list[str],
    ) -> RunResult:
        transcript_path = self._save(messages, steps, final_text, reason, cost)
        return RunResult(
            ok=ok,
            reason=reason,
            final_text=final_text,
            steps=len(steps),
            cost_usd=cost,
            transcript_path=str(transcript_path) if transcript_path else None,
            files_touched=files_touched,
            step_log=steps,
        )

    def _save(self, messages, steps, final_text, reason, cost) -> Path | None:
        run_dir = self.run_dir or (
            self.workspace.root / ".freeagent" / "runs" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        )
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "model": self.client.model,
                "reason": reason,
                "final_text": redact(final_text),
                "cost_usd": cost,
                "steps": json.loads(redact(json.dumps([asdict(step) for step in steps]))),
                "messages": json.loads(redact(json.dumps(messages))),
            }
            (run_dir / "transcript.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            (run_dir / "result.md").write_text(
                f"# freeagent run\n\n- model: `{self.client.model}`\n- reason: `{reason}`\n"
                f"- steps: {len(steps)}\n- cost: ${cost:.4f}\n\n## Final answer\n\n{redact(final_text)}\n",
                encoding="utf-8",
            )
            return run_dir
        except OSError as exc:
            logger.warning(f"could not save transcript: {exc}")
            return None
