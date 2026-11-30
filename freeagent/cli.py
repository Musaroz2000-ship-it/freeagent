"""Command-line interface for freeagent."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

from . import __version__
from .models import (
    FreeModelError,
    MissingCredentialError,
    describe_models,
    refresh_openrouter_free,
)


def _load_dotenv(path: str = ".env") -> None:
    """Load simple KEY=VALUE pairs from .env without overriding real env vars."""
    env_file = Path(path)
    if not env_file.is_file():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _cmd_run(args: argparse.Namespace) -> int:
    from .agent import run_task

    task = " ".join(args.task).strip()
    if not task:
        print("error: provide a task, e.g. freeagent run \"build a landing page\"", file=sys.stderr)
        return 2

    budget = args.budget
    if budget is None and os.getenv("FREEAGENT_MAX_BUDGET_USD"):
        budget = float(os.environ["FREEAGENT_MAX_BUDGET_USD"])

    try:
        run_task(
            task=task,
            workspace=args.workspace,
            model=args.model,
            budget=budget,
            allow_unknown_model=args.allow_unknown_model,
            temperature=args.temperature,
        )
    except (FreeModelError, MissingCredentialError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_models(args: argparse.Namespace) -> int:
    print(f"freeagent {__version__} — allowed free models\n")
    for entry in describe_models():
        if entry["provider"] == "ollama":
            mark = "local"
        elif entry["configured"]:
            mark = "ready"
        else:
            mark = "needs " + entry["env"]
        print(f"  [{mark:>22}] {entry['id']}")
        print(f"                         {entry['label']} — {entry['note']}")
    if args.refresh:
        print("\nLive OpenRouter zero-price models:")
        try:
            for item in refresh_openrouter_free():
                tools = "tools" if item["tools"] else "     "
                print(f"  {tools}  {item['id']:<52} ctx={item['context']}")
        except Exception as exc:  # network hiccup should not crash
            print(f"  (could not refresh: {exc})", file=sys.stderr)
    return 0


def _which_version(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        text = (out.stdout or out.stderr).strip().splitlines()
        return text[0] if text else "unknown"
    except Exception:
        return "not found"


def _cmd_doctor(args: argparse.Namespace) -> int:
    print(f"freeagent {__version__} — environment check\n")
    print(f"  python      {sys.version.split()[0]}")
    try:
        import openhands.sdk as sdk

        print(f"  openhands   {getattr(sdk, '__version__', 'installed')}")
    except Exception as exc:
        print(f"  openhands   MISSING ({exc})")
    print(f"  git         {_which_version(['git', '--version'])}")
    print(f"  gh          {_which_version(['gh', '--version'])}")
    print(f"  node        {_which_version(['node', '--version'])}")

    print("\n  free providers:")
    ready = False
    for entry in describe_models():
        if entry["provider"] == "ollama":
            continue
        status = "configured" if entry["configured"] else "missing key"
        if entry["configured"]:
            ready = True
        print(f"    {entry['provider']:<10} {status:<12} ({entry['env']})")

    from .models import _ollama_up

    print(f"    ollama     {'reachable' if _ollama_up() else 'not running'}")
    if not ready and not _ollama_up():
        print("\n  No free provider is ready. Set one API key (see .env.example).")
        return 1
    print("\n  Ready to run.")
    return 0


def _cmd_scaffold(args: argparse.Namespace) -> int:
    root = resources.files("freeagent").joinpath("templates")
    if not root.joinpath(args.kind).is_dir():
        kinds = sorted(p.name for p in root.iterdir() if p.is_dir())
        print(f"error: unknown template {args.kind!r}. Choose from: {', '.join(kinds)}", file=sys.stderr)
        return 2

    dest = Path(args.dest)
    if dest.exists() and any(dest.iterdir()) and not args.force:
        print(f"error: {dest} is not empty (use --force to overwrite)", file=sys.stderr)
        return 2

    with resources.as_file(root.joinpath(args.kind)) as src:
        shutil.copytree(src, dest, dirs_exist_ok=True)
    print(f"Created {args.kind} project in {dest}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="freeagent",
        description="General-purpose engineering agent that only uses free models.",
    )
    parser.add_argument("--version", action="version", version=f"freeagent {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run a task with the agent")
    run.add_argument("task", nargs="+", help="what to build or do")
    run.add_argument("-w", "--workspace", default=".", help="working directory (default: .)")
    run.add_argument("-m", "--model", default=None, help="free model id (default: auto)")
    run.add_argument("--budget", type=float, default=None, help="hard USD cost ceiling")
    run.add_argument("--temperature", type=float, default=0.2)
    run.add_argument(
        "--allow-unknown-model",
        action="store_true",
        help="permit a model id outside the free allowlist (may cost money)",
    )
    run.set_defaults(func=_cmd_run)

    models = sub.add_parser("models", help="list allowed free models")
    models.add_argument("--refresh", action="store_true", help="also fetch live OpenRouter free models")
    models.set_defaults(func=_cmd_models)

    doctor = sub.add_parser("doctor", help="check the environment and free providers")
    doctor.set_defaults(func=_cmd_doctor)

    scaffold = sub.add_parser("scaffold", help="copy a starter template")
    scaffold.add_argument("kind", help="website | telegram-bot | game | mobile-app | automation")
    scaffold.add_argument("dest", help="destination directory")
    scaffold.add_argument("--force", action="store_true", help="write into a non-empty directory")
    scaffold.set_defaults(func=_cmd_scaffold)
    return parser


def main(argv: list[str] | None = None) -> int:
    _load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
