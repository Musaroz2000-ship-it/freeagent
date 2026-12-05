# AGENTS.md

Repository memory for freeagent — a general-purpose agent restricted to free
models and free services.

## What this repo is
- Python package `freeagent` built on the OpenHands Software Agent SDK
  (`openhands-sdk`, `openhands-tools`). Agent tools: `terminal`, `file_editor`,
  `task_tracker`.
- Hard invariant: **never allow a paid model**. All model ids pass through
  `freeagent/models.py:assert_free_model`. Only allowlisted ids, `*:free`,
  `openrouter/free`, and `ollama/*` are permitted.

## Commands
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e .            # also installs openhands-sdk / openhands-tools
python -m pytest -q         # 283 tests, no network or API key needed
freeagent serve --port 8000 --data-dir ./data   # web platform (needs `cd web && npm run build` once)
freeagent doctor            # environment + provider check
freeagent models --refresh  # live OpenRouter free models
freeagent telegram         # Telegram bot (needs TELEGRAM_BOT_TOKEN + allowed IDs)
freeagent cloud status     # TaskCloud account / free hours
freeagent cloud status -p ./projects/demo
freeagent orchestrate "goal" -p ./demo --dry-run   # multi-agent plan only
freeagent orchestrate "goal" -p ./demo --max-requests 12 --max-steps 3
cd web && npm run build     # tsc --noEmit && vite build -> freeagent/server/static
```

## Layout
- `freeagent/models.py` — free-model registry, guard, credentials, LLM factory.
- `freeagent/prompt.py` — core policy + loads `playbooks/*.md`.
- `freeagent/agent.py` — builds `Agent`, runs `Conversation`, injects secrets.
- `freeagent/cli.py` — argparse CLI (`run`, `mini`, `models`, `doctor`, `scaffold`)
  and a tiny `.env` loader.
- `freeagent/mini/` — standalone engine with its own tool loop and no SDK
  dependency (`client.py`, `tools.py`, `loop.py`, `safety.py`). Keep it stdlib-only;
  it is the fallback when `openhands-sdk` is not installed.
- `freeagent/mini/github.py`, `gitlocal.py`, `github_tools.py` — GitHub REST + local
  git tools. Policy is `read` < `write` < `push` (`FREEAGENT_GITHUB_MODE` or
  `--github-mode`). Destructive actions need `confirm=true`; there is no delete tool.
  The token goes to git via `GIT_CONFIG_KEY_0`/`GIT_CONFIG_VALUE_0` env, never argv.
  Tests use a fake REST transport and a local bare repo — no network needed.
- `freeagent/platform/` — multi-agent orchestration engine. `orchestrator.py`
  wires `registry.py` (roles in `roles.py`), `planner.py`, `executor.py`,
  `runtime.py`, `verification.py`, `recovery.py`, `memory.py`, `state.py`,
  `messaging.py`, `resources.py`, `workspace.py`, `router.py`. Keep it
  stdlib-only and free-model-only.
  Invariants: every model id goes through `ModelRouter`/`assert_free_model`;
  a task is `ok` only after independent verification; runs are bounded by
  `Limits` (requests/time/cost/concurrency); each agent sees the shared project
  tree but is restricted to the tools in its `AgentSpec`.
  Persistence lives in `<project>/.freeagent/platform/` (`state.json`,
  `memory.jsonl`, `transcripts/`). Exit code is 1 when the report is not ok.
- `freeagent/server/` — FastAPI product layer around `platform/`. `config.py`
  (env + limits + data dir), `security.py` (scrypt, sessions, `safe_join`,
  `CommandPolicy`), `sandbox.py` (`TerminalSandbox`, `PreviewManager`), `db.py`
  (SQLite, WAL, one lock), `jobs.py` (`RunManager`: worker thread per run,
  global semaphore, SSE event log, stop/resume, crash recovery), `projects.py`,
  `api_*.py` routers, `app.py` (lifespan, headers, SPA fallback).
  Invariants: every path goes through `safe_join`; the terminal never uses a
  shell; secrets never leave the server (tests assert this); runs are cancelled
  and joined on shutdown.
- `freeagent/cloud/` — TaskCloud free-computer integration. `client.py` (stdlib
  REST client, retries, provider error mapping), `budget.py` (persisted free-hour
  meter, reserve, paid-plan refusal), `manager.py` (one sandbox per project,
  auto-create/resume/pause, bootstrap, file sync, ports, logs), `tools.py`
  (`cloud_*` tools for the agent), `service.py` (env config + per-project cache).
  Invariants: free plan only (`TASKCLOUD_ALLOW_PAID` is the explicit override),
  `size=default`, `always_on=false`, auto-pause on, never start below the
  reserve, pause every VM on server shutdown, never log the API key.
- `freeagent/telegram/` — Telegram front-end. `client.py` (Bot API over stdlib),
  `api.py` (Free-Ares REST client with session login), `state.py` (per-chat
  project/run), `bot.py` (commands, progress watcher, uploads, inline buttons).
  Invariants: fail closed when `FREEAGENT_TELEGRAM_ALLOWED_IDS` is empty; the bot
  calls the existing API instead of importing the engine; it never prints the
  bot token or the API password; progress edits are throttled.
- `freeagent/playbooks/` — per-domain guidance (website, mobile, telegram, game,
  code-debug, github, automation). Packaged as package data.
- `freeagent/templates/` — runnable starter projects copied by `scaffold`.
- `tests/` — guard, prompt, CLI, scaffold, SDK-wiring, mini, platform,
  `test_server_*` (web platform), `test_cloud`, `test_telegram` and
  `test_integration_telegram_flow` (Telegram → API → engine → TaskCloud).
  `tests/conftest.py` provides `ScriptedModel`, which replaces only the OpenRouter
  HTTP call; the agent loop, tools and executor under test are real.

## Conventions
- Tests must not require an API key or network. Use `monkeypatch` for env vars
  and `monkeypatch.setattr("freeagent.models._ollama_up", ...)`.
- Keep the free allowlist fail-closed. Add new providers to `FREE_MODELS` and
  the prefix/env maps in `models.py`.
- `run` task uses `nargs="+"` so flags may appear before or after the task.
- `Conversation` accepts `max_budget_per_run` (USD ceiling) and `secrets`
  (e.g. `GITHUB_TOKEN`).
- Platform tests are integration tests: several agents, real files, real
  subprocesses, only the HTTP transport is scripted. Prefer them over testing
  internals.
- Server tests must build a fresh app per test (`server_factory` fixture). The
  login limiter lives in `Services`, not in a module global — a module-level
  limiter leaked 429s into unrelated tests.
- `RunManager.shutdown()` cancels and joins worker threads; always close the
  `TestClient` so no thread writes to a closed SQLite handle.
- Free OpenRouter quota is 50 requests/day per account. `DailyQuota`
  (`platform/quota.py`, `FREEAGENT_DAILY_REQUESTS`) refuses new runs and further
  steps at the limit; `ResourceManager` calls it on every request.
- TaskCloud free plan: 20 one-time `default` hours. The budget meter is
  `<data>/cloud/budget.json`; per-project sandbox state is
  `<project>/.freeagent/cloud.json`. Cloud tests use `FakeTaskCloud` and never
  touch the network. Do not set `TASKCLOUD_ALLOW_PAID=1` in tests or CI.
- Telegram tests use `FakeTelegram`/`FakeAPI`; the integration test bridges
  `FreeAgentAPI` to a real FastAPI `TestClient` and scripts only the model.
- Free OpenRouter quota is 50 requests/day per account. A platform run spends one
  request per agent step, so `--max-requests` is the guard that saves the quota.
  Small free models often fail to emit a final message: do not lower
  `max_steps_per_task` below 3, and keep acceptance criteria on tasks.

## Web platform notes
- Product name is **Free-Ares**; the import package stays `freeagent`.
- Run history: `GET /api/projects/{id}/runs` (list) + `GET /api/runs/{id}/log`
  (replay). The workspace loads the log for finished runs so a reload keeps
  the task list.
- `failure_reason()` in `jobs.py` fills `runs.error` when the orchestrator
  returns `ok=False` without raising; without it failed runs had no message.
- `freeagent doctor --live` makes one real free-model request and exits 1 when
  models are unavailable (quota exhausted). Free-model 429s are rewritten by
  `friendly_http_error()` into an actionable, no-charge explanation.
- Deployment: `Dockerfile` (node build stage + python runtime) and
  `render.yaml` (free Docker web service). The app honours `PORT`.

## Web platform gotchas
- `GET /api/runs/{id}/events` is the SSE stream; recorded history is
  `GET /api/runs/{id}/log`. Do not mix them up in tests.
- Long-but-silent commands: the timeout is enforced by a watchdog `threading.Timer`
  that kills the process group, because a blocking stdout read never returns.
- The SSE generator closes when the run reaches a terminal status, so a client
  streaming a finished run gets the replay and then EOF.

## Notes
- No live LLM test is possible without a free provider key or local Ollama;
  verify wiring with a dummy key (`OPENROUTER_API_KEY=dummy`).
- `freeagent` also exists on PyPI; editable install shadows it, which is fine.
