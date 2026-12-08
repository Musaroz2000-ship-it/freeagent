# AGENTS.md

Repository memory for freeagent — a general-purpose agent restricted to free
models and free services.

## What this repo is
- Python package `freeagent` built on the OpenHands Software Agent SDK
  (`openhands-sdk`, `openhands-tools`). Agent tools: `terminal`, `file_editor`,
  `task_tracker`.
- Hard invariant: **no paid model runs unless the user explicitly opts in**.
  All model ids pass through `freeagent/models.py:assert_free_model`. Free
  allowlist, `*:free`, `openrouter/free` and `ollama/*` always pass. The only
  paid exception is a closed list of official OpenAI ids (`PRIMARY_MODELS`)
  and only with `FREEAGENT_ALLOW_PAID_PRIMARY=1` plus `OPENAI_API_KEY`; without
  the opt-in the key is ignored and those ids are refused. `is_free_model`
  stays strict, so catalogs and rankings never include a paid id. Docs:
  `docs/ai-providers.md`.

## Commands
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e .            # also installs openhands-sdk / openhands-tools
python -m pytest -q         # 300 tests, no network or API key needed
freeagent serve --port 8000 --data-dir ./data   # web platform (needs `cd web && npm run build` once)
freeagent doctor            # environment + provider check
freeagent models --refresh  # live OpenRouter free models
freeagent telegram         # Telegram bot (needs TELEGRAM_BOT_TOKEN + allowed IDs)
freeagent cloud status     # selected cloud provider / free hours
freeagent cloud status -p ./projects/demo
freeagent orchestrate "goal" -p ./demo --dry-run   # multi-agent plan only
freeagent orchestrate "goal" -p ./demo --max-requests 12 --max-steps 3
cd web && npm run build     # tsc --noEmit && vite build -> freeagent/server/static
python scripts/backup.py --data-dir ./data --out /backups/fa-$(date -u +%Y%m%dT%H%M%SZ)
python scripts/backup.py --check /backups/fa-...   # integrity + checksums
python scripts/browser_smoke.py   # live browser check in a throwaway E2B sandbox
python scripts/documents_smoke.py # live PDF/DOCX/XLSX/CSV/TXT check in an E2B sandbox
```

## Layout
- `freeagent/safefs.py` — the only sanctioned way to read or write the local
  workspace: `SafeRoot` walks path components with `dir_fd` + `O_NOFOLLOW`,
  refuses absolute paths, `..` and `.git`, and never follows a symlink. Used by
  the git tools (`read_entry`), verification checks, `cloud_sync`, the file tree
  and `browser_download` (`mkdir` + `write_bytes`).
- `freeagent/models.py` — free-model registry, guard, credentials, LLM factory.
- `freeagent/prompt.py` — core policy + loads `playbooks/*.md`.
- `freeagent/ai/` — AI Router plumbing (stdlib-only). `journal.py` records one row
  per model HTTP attempt in SQLite (`<data>/ai/journal.db`; CLI runs use
  `<project>/.freeagent/ai/journal.db`). `client.py` defines `ChatClient` and the
  OpenAI-compatible adapters (OpenAI, OpenRouter, Gemini, Groq, Cerebras,
  Mistral, Ollama); `providers.py` maps a model id to its provider, base URL and
  key env, marks the paid ones (`ProviderSpec.paid`), and `build_client()`
  returns the matching adapter. A paid provider is only "ready" when the user
  opted in (`FREEAGENT_ALLOW_PAID_PRIMARY=1`). `catalog.py` merges the static
  allowlist with live listings (OpenRouter `/models`, local Ollama `/api/tags`)
  and keeps Gemini/Groq/Cerebras/Mistral on the static list; caches are per
  provider (`models-<provider>.json`) with stale-cache fallback.
  `platform.router.ModelCatalog.load_platform()` builds the routing pool from it
  (routable providers only, see `ROUTABLE_PROVIDERS`), falling back to the legacy
  `models.json` cache and finally to `DEFAULT_MODEL`.
  `providers.available_providers()` (30 s cache) is the readiness gate: a key for
  remote providers, `models._ollama_up()` for local Ollama. `ModelRouter` only
  picks ready providers; `next_alternative()` switches to another provider and
  never returns a tried model. `runtime` catches a switchable `ProviderError`
  (`is_switchable_error`: 401/403, 429, 5xx, 404, network, missing key) and
  re-runs the same step on the new provider; 400/422 are user errors and are
  never retried elsewhere. `default_client_factory` is `build_client`.
  `ai/health.py` keeps a per-provider ledger (`<data>/ai/health.json`): daily
  attempts/ok/failed, last error and success times, and a circuit breaker
  (3 consecutive failures -> 60 s cooldown, doubling to 15 min). The router only
  picks providers that are `allows()`-true, so quotas never mix and a broken
  provider is skipped until its cooldown ends. `GET /api/models/providers` and
  `freeagent doctor` show the ledger without keys.
  Invariants: `assert_free_model` on every path, an adapter refuses ids of another
  provider, secrets are redacted, tests use fake transports only.
- `freeagent/agent.py` — builds `Agent`, runs `Conversation`, injects secrets.
- `freeagent/cli.py` — argparse CLI (`run`, `mini`, `models`, `doctor`, `scaffold`)
  and a tiny `.env` loader.
- `freeagent/mini/` — standalone engine with its own tool loop and no SDK
  dependency (`client.py`, `tools.py`, `loop.py`, `safety.py`). Keep it stdlib-only;
  it is the fallback when `openhands-sdk` is not installed.
- `freeagent/mini/github.py`, `gitlocal.py`, `github_tools.py` — GitHub REST + local
  git tools. Policy is `read` < `write` < `push` (`FREEAGENT_GITHUB_MODE` or
  `--github-mode`). Destructive actions need `confirm=true`; there is no delete tool.
  The token never reaches a git process: pushes upload blobs/tree/commit/ref
  through the Git Data API, so it stays in the server process.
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
- `freeagent/isolation.py` — the security boundary for **every** command an
  agent can run. `TerminalSandbox`, `PreviewManager`, `Workspace.run_command`
  (the `run_command` tool of all platform roles) and `CommandCheck` (`cmd:`
  acceptance) all go through `run_shell`/`run_argv`, which wrap the command in
  bubblewrap (own mount/pid/ipc/uts namespaces, `--clearenv` with the
  `SANDBOX_ENV` allowlist, no capabilities, read-only `/usr` `/etc` `/opt`,
  only the project workspace writable). The allowlist in `CommandPolicy` and
  `DENIED_COMMANDS` are defence in depth, **not** boundaries: `python3 -c`,
  `find -exec` and `git -c alias.x=!cmd` run arbitrary code.
  `detect_isolation()` probes the real layout; when it fails every path
  returns a safe error (the HTTP terminal answers 503, tools return
  `command not run: ...`, checks fail) and the cloud computer is the only way
  to run commands. Never add an unsandboxed fallback: `tests/conftest.py`
  patches `freeagent.isolation._cached` with `HostIsolation` for tests only.
  `FREEAGENT_TERMINAL=off` disables the terminal, `FREEAGENT_TERMINAL_NETWORK=off`
  unshares its network (previews force network on, they need loopback).
  Agent `run_command` and `cmd:` checks keep network access off for checks and
  on for tools (package installs); this is the remaining policy gap.
  Local git commands (`mini/gitlocal.py`) also run in the sandbox, because
  `.git/config` and `.gitattributes` can name hooks and filters; they always
  pass `GIT_HARDENING` (`core.hooksPath=/dev/null`, `core.fsmonitor=false`,
  `credential.helper=`, `protocol.ext.allow=never`, `core.sshCommand=ssh`).
  GitHub pushes never start a git process: `git_push`/`github_save_project`
  upload blobs, tree, commit and ref through the Git Data API, so the token
  stays in the server process. `LocalGit.push` accepts local remotes only.
  Tracked files are read with `LocalGit.read_entry`: absolute paths, `.git`
  and `..` are refused, every component is opened relative to the root dir fd
  with `O_NOFOLLOW`, and a symlink is stored as git stores it (mode `120000`,
  the link text as the blob) — a symlink never exposes its target's content.
  `_api_push` reads every entry before the first request, so one unsafe path
  aborts the push with nothing uploaded.
  `freeagent run` uses `SandboxedTerminal` (`freeagent/agent.py`), a
  `ToolExecutor` registered as `freeagent_terminal` that sends every command
  through `run_shell`; the SDK's own executor never runs. `freeagent doctor`
  prints the sandbox status.
- `freeagent/cloud/` — cloud-computer integration with two interchangeable
  backends: TaskCloud (stdlib REST, default) and E2B (official `e2b` SDK,
  optional extra). `backends/` holds both adapters; `client.py` is the TaskCloud
  REST client, `budget.py` the persisted free-hour meter, `manager.py` one
  sandbox per project, `tools.py` the `cloud_*` tools, `service.py` provider
  selection + per-project cache, `errors.py` shared `CloudError` types.
  TaskCloud invariants: free plan only (`TASKCLOUD_ALLOW_PAID` is the explicit
  override), `size=default`, `always_on=false`, auto-pause on, never start
  below the reserve. Both backends pause every known VM on server shutdown and
  never log either API key.
  `FREEAGENT_CLOUD_BACKEND=auto|taskcloud|e2b`; `auto` prefers TaskCloud when
  both keys exist. E2B uses `lifecycle.on_timeout=pause`, a 1-hour default
  session, and `budget-e2b.json`; state files carry `provider` so switching
  never reuses the wrong sandbox id. Setup: `docs/e2b-cloud-setup.md`.
- `freeagent/browser/` — the agent's own browser: Chromium + Playwright inside
  the project's E2B sandbox. `policy.py` (`UrlPolicy`) decides which URLs may be
  opened, `daemon.py` runs in the sandbox (one Chromium, JSON endpoint on
  `127.0.0.1:8765`, `serve`/`client` subcommands), `session.py` (`BrowserSession`)
  uploads the daemon, installs Playwright, starts it in the background and posts
  one action per call, `tools.py` the `browser_*` tools (including
  `browser_download`, which saves through `SafeRoot` into `downloads/`).
  Invariants: every URL goes through `UrlPolicy` twice (server and daemon, on
  navigation and on every redirect); private/loopback/link-local/CGNAT/metadata
  addresses, `*.internal`, non-http(s) schemes, URLs with embedded credentials and
  legacy numeric hosts are refused; the daemon starts with `env -i HOME PATH` so
  no server secret reaches Chromium; form values are never stored; the storage
  state and screenshots live in `<project>/.freeagent/browser/` with mode 0600.
  E2B only (TaskCloud cannot host Chromium) — `browser_available` in
  `/api/health` tells the UI. Downloads: 5 MiB default and hard cap, 60 s
  default / 120 s cap, at most 2 per project (`busy` beyond that), 5 redirects,
  destination always workspace-relative (`downloads/` by default), existing
  files never overwritten, mode 0644 and never executed. The daemon writes to
  `/home/user/.freeagent-browser/downloads/<token>/`, the server pulls the bytes
  with `CloudComputer.read_bytes` (binary; `read_file` is text-only and
  app-dir-bound) and deletes the token directory. Every hop of a download
  redirect goes through `UrlPolicy` because the daemon requests with
  `max_redirects=0` and follows `Location` itself. Metadata (name, MIME, size,
  source URL, redirect chain, sha256, time) goes back to the model and into the
  private ledger `<project>/.freeagent/browser/downloads.json`. Docs:
  `docs/browser.md`.
- `freeagent/documents/` — read-only analysis of project files (stdlib only, no
  third-party parsers). `detect.py` (magic bytes first, extension second),
  `text.py` (control/bidi stripping + `wrap_untrusted`), `office.py` (guarded
  zip reader + DTD-refusing XML parser), `pdf.py`, `docx.py`, `xlsx.py`,
  `tabular.py`, `plain.py`, `limits.py` (`Limits`/`Deadline`), `service.py`
  (`DocumentService`, the only entry point), `tools.py` (`document_detect`,
  `document_extract`, `document_structure`; `DOCUMENT_TOOLS` is imported by
  `platform/roles.py`).
  Invariants: every read goes through `SafeRoot` (`..`, absolute paths, `~`,
  `.git`, symlinks refused); parsers are bounded by `Limits` and check
  `Deadline` inside structural loops; zip entry count/size and encrypted entries
  are rejected before reading; XML with `<!DOCTYPE`/`<!ENTITY` is refused before
  `ElementTree`; macros, formulas, attachments and external links are never
  executed or opened; extracted text is wrapped between
  `<<<BEGIN UNTRUSTED DOCUMENT DATA>>>` markers with chat markers defused, and
  every tool result carries `"untrusted": true` plus a notice. Docs:
  `docs/documents.md`.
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
  `test_server_*` (web platform), `test_cloud`, `test_e2b`, `test_browser_*`
  (policy, daemon, session, tools, download), `test_documents_*` (formats, pdf,
  office, safety), `test_telegram` and
  `test_integration_telegram_flow` (Telegram → API → engine → cloud computer).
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
- TaskCloud free plan: 20 one-time `default` hours. Its budget meter is
  `<data>/cloud/budget.json`; E2B uses `<data>/cloud/budget-e2b.json`. Per-project
  sandbox state is `<project>/.freeagent/cloud.json` with a `provider` field.
  Cloud tests use `FakeTaskCloud`/`FakeSandbox` and never touch the network.
  Do not set `TASKCLOUD_ALLOW_PAID=1` in tests or CI.
- Telegram tests use `FakeTelegram`/`FakeAPI`; the integration test bridges
  `FreeAgentAPI` to a real FastAPI `TestClient` and scripts only the model.
- Free OpenRouter quota is 50 requests/day per account. A platform run spends one
  request per agent step, so `--max-requests` is the guard that saves the quota.
  Small free models often fail to emit a final message: do not lower
  `max_steps_per_task` below 3, and keep acceptance criteria on tasks.

## Browser gotchas
- Chromium in a free E2B sandbox (≈470 MB RAM) dies with `V8 process OOM
  (Failed to reserve virtual memory for CodeRange)` unless it starts with
  `--js-flags=--jitless`. That also disables WebAssembly.
- The Playwright sync API is bound to the thread that created it, so the daemon
  uses a plain `HTTPServer`, not `ThreadingHTTPServer`; every request must stay on
  that one thread. Do not parallelise browser calls per project.
- `browser_close` responds and then shuts the daemon down (`on_close` →
  `httpd.shutdown`), because a dead driver cannot serve the next call. `ensure()`
  starts a fresh daemon and it reloads `state.json` by itself.
- Start the daemon through `CloudComputer.exec(..., background=True)`: a plain
  `nohup ... &` keeps the E2B command open until its timeout and the daemon dies
  with it.
- `pip install playwright` alone is not enough: `sudo playwright install-deps
  chromium` installs the system libraries (E2B gives the user passwordless sudo).
- Tests never need Chromium: `FakeDriver`/`FakeSession`/`FakeComputer` replace it.
- Document fixtures are generated in memory (`tests/document_fixtures.py`):
  hand-built PDFs (including compressed streams and a positioned table), minimal
  DOCX/XLSX zips. Never commit binary sample files.
- A `.docx`/`.xlsx` whose zip has no office parts is `corrupt`, not
  `unsupported`: the extension promised a document. A zip with a different
  extension is still detected by its contents.
- `document_extract` never touches the filesystem for writing; a test asserts
  the project tree is unchanged after detect/extract/structure.
- PDF tables are a layout heuristic (columns split on horizontal gaps > 12pt),
  so tests assert on simple, positioned text rather than complex layouts.
- Download redirects are followed by hand: `APIRequestContext.get(...,
  max_redirects=0)` returns the 3xx, then the daemon joins `Location` and checks
  the policy again. Do not switch to the default redirect handling — it would
  hide intermediate hops from the policy.
- httpbin answers `403` for `redirect-to` targets in private ranges, so the live
  smoke uses `https://httpbin.org/redirect/2` for the redirect check; the
  metadata-redirect case is covered by unit tests instead.
- A failed download must not leave state behind: the daemon removes its token
  directory on error, and the server refuses any path outside
  `/home/user/.freeagent-browser/downloads/` before reading or deleting.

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
- AI Router panel is the `Models` page (`web/src/pages/Models.tsx`, route
  `#/models`): tabs Providers / Models / Requests / History / Settings. It is
  fed by `GET /api/models/providers` (health + quota + circuit),
  `GET /api/models/stats?hours=24` (journal aggregates, failover switches),
  `GET /api/models/history` (router reason joined with the task result),
  `GET /api/models/weights`, and `POST /api/models/refresh` (listings only).
  Selection weights, daily limits and circuit settings live in `/api/settings`
  under `ai_weights`, `provider_limits`, `circuit`; `RunManager._apply_ai_settings()`
  re-applies them on start. Per-project pins use
  `PUT/DELETE /api/projects/{id}/model` and win over the global `model_pin`.
- `scripts/serve.sh` starts the server with the cloud key taken from the
  environment (it refuses to start without `E2B_API_KEY`); defaults are
  backend `e2b`, port 12000, `--data-dir ./data`. The agent runtime has no
  supervisor and is reaped when idle, so a permanent deployment belongs on a
  Render service with a persistent disk (`render.production.yaml`) or a systemd
  host — see `docs/deployment.md` and `docs/hosting-storage.md`.
- `docs/hosting-storage.md` maps `./data` (SQLite, project trees, trash, E2B
  meter, AI journal) and the hosting options: `render.yaml` is a demo on the
  free plan (ephemeral filesystem, wiped on every deploy/spin-down);
  `render.production.yaml` adds a paid instance and a 5 GB disk at `/data`.
  `scripts/backup.py` snapshots both SQLite files through the online backup
  API, copies project trees with symlinks preserved, writes a manifest and
  supports `--check`; `tests/test_backup.py` covers backup and restore.
- Deployment: `Dockerfile` (node build stage + python runtime) and
  `render.yaml` (free Docker web service). The app honours `PORT`.

## Robustness of the agent loop (small free models)
- A repeated identical tool call gets `MAX_NUDGES` (2) corrective tool messages
  before the task fails with `repeated_tool_call`; the nudge text is written to
  the transcript so the reason is visible. Never lower it to 0: models loop.
- `ResourceExhausted` must propagate out of `AgentRuntime.run` (like
  `RunCancelled`); the executor turns it into a blocked task plus
  `halted_reason`. Swallowing it made a spent budget look like a model failure
  and burned more attempts.
- `RunReport.halted` carries that reason; `failure_reason()` in `jobs.py`
  translates it ("request budget ... raise the limit or resume the run later").
- `Workspace.dispatch` validates required arguments against the local schemas
  before calling, so `write_file` without `content` returns an actionable hint
  instead of a Python `TypeError`. Remote tools validate themselves.
- `FREEAGENT_MAX_TOKENS` (default 4096) and `FREEAGENT_REQUEST_TIMEOUT` are read
  by `default_client_factory`; a 2048 output cap truncates file writes.

## Web platform gotchas
- `GET /api/models` lists only routable (OpenRouter) models; `?all=1` adds every
  provider with a `routable` flag, and the response carries per-provider
  `providers` sources. A pin from a non-routable provider fails with a clear
  "cannot run yet" message instead of being sent to the wrong provider.
- `GET /api/runs/{id}/events` is the SSE stream; recorded history is
  `GET /api/runs/{id}/log`. Do not mix them up in tests.
- Long-but-silent commands: the timeout is enforced by a watchdog `threading.Timer`
  that kills the process group, because a blocking stdout read never returns.
- The SSE generator closes when the run reaches a terminal status, so a client
  streaming a finished run gets the replay and then EOF.

## Notes
- Docs: `docs/architecture.md` (layers, task flow, storage, API) and
  `docs/run.md` (install, env vars, server/bot/CLI, backup, troubleshooting,
  honest limits). Keep them in sync when a route or a limit changes.
- No live LLM test is possible without a free provider key or local Ollama;
  verify wiring with a dummy key (`OPENROUTER_API_KEY=dummy`).
- `freeagent` also exists on PyPI; editable install shadows it, which is fine.
