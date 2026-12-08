"""Command-line interface for freeagent."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from importlib import resources
from pathlib import Path

from . import __version__
from .isolation import default_isolation
from .models import (
    PRIMARY_OPT_IN_ENV,
    FreeModelError,
    MissingCredentialError,
    describe_models,
    describe_primary_models,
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


def _cmd_mini(args: argparse.Namespace) -> int:
    from .documents import DocumentTools
    from .mini import AgentLoop, GitHubTools, OpenRouterClient, OpenRouterError, Workspace, setup_logging

    task = " ".join(args.task).strip()
    if not task:
        print('error: provide a task, e.g. freeagent mini "build a CLI todo app"', file=sys.stderr)
        return 2

    setup_logging(verbose=args.verbose)
    try:
        client = OpenRouterClient(model=args.model, temperature=args.temperature)
        github = GitHubTools.from_env(
            args.workspace, mode=args.github_mode, isolation=default_isolation()
        )
        workspace = Workspace(
            args.workspace,
            github=github,
            documents=DocumentTools(args.workspace),
            isolation=default_isolation(),
        )
        print(f"model: {client.model}")
        print(f"workspace: {workspace.root}")
        if github is None:
            print("github: disabled (GITHUB_TOKEN is not set)")
        else:
            print(f"github: enabled, mode={github.policy.mode}")
        result = AgentLoop(
            client,
            workspace,
            max_steps=args.max_steps,
            max_seconds=args.timeout,
        ).run(task)
    except (FreeModelError, OpenRouterError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    status = "OK" if result.ok else "STOPPED"
    print(f"\nresult: {status} ({result.reason}) | steps={result.steps} | cost=${result.cost_usd:.4f}")
    if result.files_touched:
        print("files touched:", ", ".join(sorted(set(result.files_touched))))
    if result.transcript_path:
        print("transcript:", result.transcript_path)
    if result.final_text:
        print(f"\n{result.final_text}")
    return 0 if result.ok else 1


def _slug(text: str, limit: int = 40) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in text).strip("-")
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return (cleaned[:limit].rstrip("-") or "project")


def _cmd_orchestrate(args: argparse.Namespace) -> int:
    import asyncio

    from .ai.providers import available_providers
    from .mini import GitHubTools
    from .platform import (
        Limits,
        LlmPlanner,
        ModelCatalog,
        ModelRouter,
        ROUTABLE_PROVIDERS,
        Orchestrator,
        ProjectWorkspace,
        TemplatePlanner,
        builtin_registry,
        default_client_factory,
        make_llm_critic,
    )

    goal = " ".join(args.task).strip()
    if not goal:
        print('error: provide a goal, e.g. freeagent orchestrate "build a todo API"', file=sys.stderr)
        return 2

    project_dir = args.project or f"./projects/{_slug(goal)}"
    github = GitHubTools.from_env(
        project_dir, mode=args.github_mode, isolation=default_isolation()
    )
    project = ProjectWorkspace(project_dir, github=github, isolation=default_isolation())
    limits = Limits(
        max_requests=args.max_requests,
        max_seconds=args.max_seconds,
        max_concurrency=args.parallel,
        max_steps_per_task=args.max_steps,
    )
    registry = builtin_registry()
    catalog = ModelCatalog.load_platform(project.cache_dir)
    from .ai.health import ProviderHealth

    health = ProviderHealth(project.internal_dir / "ai" / "health.json")
    from .models import primary_model

    router = ModelRouter(
        catalog,
        pin=args.model,
        providers=ROUTABLE_PROVIDERS,
        availability=available_providers,
        health=health,
        primary=primary_model(),
    )
    journal = None
    if not args.dry_run:
        from .ai.journal import AIJournal

        journal = AIJournal(project.internal_dir / "ai" / "journal.db")
    orchestrator = Orchestrator(
        project,
        registry=registry,
        catalog=catalog,
        router=router,
        limits=limits,
        client_factory=default_client_factory,
        planner=TemplatePlanner(
            registry=registry,
            include_research=not args.no_research,
            include_security=not args.no_security,
        ),
        journal=journal,
        health=health,
    )
    if args.planner == "llm":
        orchestrator.planner = LlmPlanner(
            default_client_factory,
            model=router.choose("lead"),
            registry=registry,
            fallback=TemplatePlanner(registry=registry),
        )
    if args.critic:
        orchestrator.verifier.critic = make_llm_critic(
            default_client_factory,
            router.choose("qa"),
            orchestrator.resources,
            failover=orchestrator.failover_model,
            health=health,
        )

    tasks = orchestrator.plan(goal)
    print(f"goal: {goal}")
    print(f"project: {project.root}")
    print(f"github: {'enabled, mode=' + github.policy.mode if github else 'disabled'}")
    print(f"limits: {args.max_requests} requests, {args.max_seconds:.0f}s, parallel={args.parallel}")
    print("\nplan:")
    for index, task in enumerate(tasks, 1):
        deps = ",".join(task.depends_on) or "-"
        print(f"  {index}. [{task.role:<9}] {task.title} (deps: {deps})")

    if args.dry_run:
        print("\ndry run: nothing executed")
        return 0

    report = asyncio.run(orchestrator.execute(goal, resume=args.resume, tasks=tasks))

    print("\nresults:")
    for result in report.results:
        status = "ok" if result.get("ok") else "FAIL"
        print(
            f"  [{status:<4}] {result.get('agent', '?'):<9} {result.get('model', '?')} "
            f"steps={result.get('steps', 0)} ${result.get('cost_usd', 0):.4f}"
        )
        summary = (result.get("summary") or "").strip().splitlines()
        if summary:
            print(f"         {summary[0][:160]}")
        if result.get("error"):
            print(f"         error: {str(result['error'])[:160]}")

    print(
        f"\nsummary: {'OK' if report.ok else 'FAILED'} | tasks={len(report.tasks)} "
        f"| requests={report.requests} | cost=${report.cost_usd:.4f} | {report.duration_s:.1f}s"
    )
    print(f"state: {report.state_path}")
    print(f"memory: {report.memory_path}")
    if journal is not None:
        print(f"journal: {journal.path}")
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False, default=str))
    return 0 if report.ok else 1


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
    primary = describe_primary_models()
    print("\nPrimary model (official OpenAI API, billed, opt-in):")
    for entry in primary:
        if not entry["enabled"]:
            mark = "off: set " + PRIMARY_OPT_IN_ENV
        elif entry["selected"]:
            mark = "selected"
        elif entry["configured"]:
            mark = "available"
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
    sandbox = default_isolation()
    state = "available" if sandbox.available else f"UNAVAILABLE — {sandbox.reason}"
    print(f"  sandbox     {sandbox.name} ({state})")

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

    from .ai.health import ProviderHealth, limits_for
    from .ai.providers import PROVIDERS, available_providers

    ready_providers = available_providers()
    health_file = Path(os.getenv("FREEAGENT_DATA_DIR") or "data") / "ai" / "health.json"
    health = ProviderHealth(health_file if health_file.is_file() else None)
    snapshot = health.snapshot()
    print("\n  provider limits and health (no keys shown):")
    for spec in PROVIDERS:
        state = snapshot.get(spec.id, {})
        limit = state.get("daily_limit", limits_for(spec.id).daily_requests)
        source = state.get("limit_source", limits_for(spec.id).source)
        used = state.get("attempts_today", 0)
        quota = "unlimited" if not limit else f"{used}/{limit}"
        circuit = " circuit=OPEN" if state.get("circuit_open") else ""
        last_error = state.get("last_error_kind") or "-"
        print(
            f"    {spec.id:<10} ready={'yes' if spec.id in ready_providers else 'no ':<3} "
            f"quota={quota:<10} source={source:<8} last_error={last_error:<14}{circuit}"
        )

    live_ok: bool | None = None
    if getattr(args, "live", False):
        print("\n  live free-model probe (one request, costs nothing):")
        from .mini.client import DEFAULT_MODEL, OpenRouterClient

        try:
            result = OpenRouterClient(model=DEFAULT_MODEL, max_retries=0).chat(
                [{"role": "user", "content": "Reply with the single word: ready"}]
            )
            text = (result.message.get("content") or "").strip().replace("\n", " ")[:60]
            live_ok = True
            print(f"    OK         {DEFAULT_MODEL} -> {text!r}")
        except Exception as exc:  # noqa: BLE001 - doctor reports, never raises
            live_ok = False
            print(f"    UNAVAILABLE {type(exc).__name__}")
            print(f"    {str(exc)[:400]}")
    if not ready and not _ollama_up():
        print("\n  No free provider is ready. Set one API key (see .env.example).")
        return 1
    if live_ok is False:
        print("\n  Free models are unavailable right now (see the probe above).")
        return 1
    if live_ok:
        print("\n  Free models answered a live request. Ready to run.")
        return 0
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


def _cmd_telegram(args: argparse.Namespace) -> int:
    from .telegram import BotConfig, FreeAgentAPI, TelegramBot, TelegramClient

    config = BotConfig.from_env()
    if args.api_url:
        config.api_url = args.api_url
    if args.data_dir:
        config.data_dir = Path(args.data_dir)
        config.state_path = config.data_dir / "telegram-state.json"
        if not config.password:
            from .telegram.bot import _resolve_password

            config.password = _resolve_password(config.data_dir)
    if args.allowed_ids:
        from .telegram.bot import _parse_ids

        config.allowed_ids = _parse_ids(args.allowed_ids)
    try:
        config.validate()
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    api = FreeAgentAPI(
        config.api_url, username=config.username, password=config.password, timeout=config.request_timeout
    )
    bot = TelegramBot(TelegramClient(config.token), api, config)
    print(f"Free-Ares Telegram bot polling {config.api_url} (allowed IDs: {sorted(config.allowed_ids)})")
    try:
        bot.run_forever()
    except KeyboardInterrupt:
        return 0
    return 0


def _cmd_cloud(args: argparse.Namespace) -> int:
    from .cloud import CloudService, CloudServiceConfig

    config = CloudServiceConfig.from_env()
    if getattr(args, "backend", None):
        config.backend = args.backend
        if args.backend != "auto":
            key_name = "TASKCLOUD_API_KEY" if args.backend == "taskcloud" else "E2B_API_KEY"
            enabled = os.getenv("FREEAGENT_CLOUD_ENABLED", "1").strip().lower()
            if enabled not in {"0", "false", "no", "off", ""}:
                config.enabled = bool(os.getenv(key_name))
    service = CloudService(args.data_dir or os.getenv("FREEAGENT_DATA_DIR") or "data", config=config)
    if not service.enabled:
        print(
            f"{service.backend.label} is not configured: set {service.backend.api_key_env} "
            "or FREEAGENT_CLOUD_BACKEND=taskcloud|e2b.",
            file=sys.stderr,
        )
        return 2
    if args.project:
        project_dir = Path(args.project).resolve()
        project_id = project_dir.name
        if args.action == "status":
            print(json.dumps(service.status(project_id, project_dir, refresh_usage=True), indent=2, default=str))
            return 0
        if args.action == "pause":
            print(json.dumps(service.pause(project_id, project_dir), indent=2, default=str))
            return 0
        if args.action == "ensure":
            computer = service.for_project(project_id, project_dir)
            sandbox = computer.ensure_running()
            print(json.dumps({"sandbox_id": sandbox.get("id"), "state": sandbox.get("state")}, indent=2))
            return 0
    print(json.dumps(service.account(), indent=2, default=str))
    return 0


def _cmd_serve(args) -> int:
    """Start the web platform. The admin password is never printed."""
    import uvicorn

    from .server.app import create_app
    from .server.config import ServerConfig

    config = ServerConfig.from_env(args.data_dir)
    if args.host:
        config.host = args.host
    if args.port:
        config.port = args.port
    config.ensure_dirs()
    app = create_app(config)
    print(f"FreeAgent platform on http://{config.host}:{config.port}")
    print(f"data directory: {config.data_dir}")
    if not (config.data_dir / "freeagent.db").with_suffix(".db").exists():
        print(f"admin credentials file (0600): {config.secrets_path}")
    uvicorn.run(app, host=config.host, port=config.port, log_level=args.log_level)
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

    mini = sub.add_parser("mini", help="run a task with the built-in loop (no SDK)")
    mini.add_argument("task", nargs="+", help="what to build or do")
    mini.add_argument("-w", "--workspace", default=".", help="working directory (default: .)")
    mini.add_argument("-m", "--model", default=None, help="free model id, e.g. some/model:free")
    mini.add_argument("--max-steps", type=int, default=12, help="hard step limit (default: 12)")
    mini.add_argument("--timeout", type=float, default=900.0, help="wall-clock limit in seconds")
    mini.add_argument("--temperature", type=float, default=0.2)
    mini.add_argument(
        "--github-mode",
        choices=("read", "write", "push"),
        default=None,
        help="GitHub access level (default: read; env FREEAGENT_GITHUB_MODE)",
    )
    mini.add_argument("-v", "--verbose", action="store_true", help="show full tool arguments and output")
    mini.set_defaults(func=_cmd_mini)

    serve = sub.add_parser("serve", help="run the FreeAgent web platform")
    serve.add_argument("--host", default=None, help="bind address (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=None, help="port (default 8000)")
    serve.add_argument("--data-dir", default=None, help="where projects and the database live")
    serve.add_argument("--log-level", default="info")
    serve.set_defaults(func=_cmd_serve)

    orch = sub.add_parser("orchestrate", help="run a multi-agent project build")
    orch.add_argument("task", nargs="+", help="the goal to build")
    orch.add_argument("-p", "--project", default=None, help="project directory (default: ./projects/<slug>)")
    orch.add_argument("--max-requests", type=int, default=20, help="hard model-request budget")
    orch.add_argument("--max-seconds", type=float, default=900.0, help="wall-clock budget")
    orch.add_argument("--parallel", type=int, default=2, help="max concurrent agents")
    orch.add_argument("--max-steps", type=int, default=8, help="max tool steps per task")
    orch.add_argument("--model", default=None, help="pin one free model for every agent")
    orch.add_argument("--planner", choices=("template", "llm"), default="template")
    orch.add_argument("--no-research", action="store_true", help="skip the research stage")
    orch.add_argument("--no-security", action="store_true", help="skip the security review stage")
    orch.add_argument("--critic", action="store_true", help="add an independent LLM review pass")
    orch.add_argument("--resume", action="store_true", help="resume a previous run in this project")
    orch.add_argument("--dry-run", action="store_true", help="print the plan and exit")
    orch.add_argument("--json", action="store_true", help="print the full report as JSON")
    orch.add_argument(
        "--github-mode", choices=("read", "write", "push"), default=None, help="GitHub access level"
    )
    orch.set_defaults(func=_cmd_orchestrate)

    models = sub.add_parser("models", help="list allowed free models")
    models.add_argument("--refresh", action="store_true", help="also fetch live OpenRouter free models")
    models.set_defaults(func=_cmd_models)

    doctor = sub.add_parser("doctor", help="check the environment and free providers")
    doctor.add_argument("--live", action="store_true", help="make one real free-model request")
    doctor.set_defaults(func=_cmd_doctor)


    telegram = sub.add_parser("telegram", help="run the Telegram bot against the Free-Ares API")
    telegram.add_argument("--api-url", default=None, help="Free-Ares API base URL (default env FREEAGENT_API_URL)")
    telegram.add_argument("--data-dir", default=None, help="data dir with admin-password.txt and bot state")
    telegram.add_argument("--allowed-ids", default=None, help="comma-separated Telegram IDs allowed to use the bot")
    telegram.set_defaults(func=_cmd_telegram)

    cloud = sub.add_parser("cloud", help="inspect or pause the cloud computer (TaskCloud or E2B)")
    cloud.add_argument("action", choices=("status", "ensure", "pause"), nargs="?", default="status")
    cloud.add_argument("-p", "--project", default=None, help="local project directory")
    cloud.add_argument("--data-dir", default=None, help="FreeAgent data directory (budget state)")
    cloud.add_argument(
        "--backend",
        choices=("auto", "taskcloud", "e2b"),
        default=None,
        help="cloud provider for this command (default: FREEAGENT_CLOUD_BACKEND or auto)",
    )
    cloud.set_defaults(func=_cmd_cloud)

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
