# Free-Ares

**Free-Ares** is an autonomous AI development platform: a web product with a
real multi-agent engine inside it. The Python package is still called
`freeagent` (CLI: `freeagent`), so existing installs and scripts keep working.

A general-purpose AI engineering agent that builds **websites, mobile apps,
Telegram bots, games**, writes and debugs code, manages **GitHub repositories**,
and automates tasks — running **only on free models and free services**.

No paid subscriptions. No credit card. No automatic charges.

Built on the [OpenHands Software Agent SDK](https://docs.openhands.dev/sdk)
with a hard free-model guard, so it physically cannot start on a paid model
unless you explicitly override it.

## How the zero-cost guarantee works

1. **Model allowlist.** Every model id is checked before the agent starts. Only
   these pass: ids in the built-in free list, any `:free` OpenRouter model, the
   `openrouter/free` auto-router, and local `ollama/*` models. Anything else
   raises an error. (`--allow-unknown-model` exists but warns loudly.)
2. **Free-tier providers only.** The built-in list uses providers that offer a
   free tier without a card. The agent is instructed never to enable billing.
3. **Optional hard budget.** `--budget 0` (or `FREEAGENT_MAX_BUDGET_USD`) is
   passed to the SDK as a per-run USD ceiling, as defense in depth.
4. **Free services by default.** The playbooks steer hosting to GitHub Pages /
   Cloudflare Pages / Netlify / Vercel Hobby, CI to GitHub Actions, and bots to
   the free Telegram Bot API.

## Quickstart

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e .

cp .env.example .env        # put ONE free API key in it
freeagent doctor            # confirm a free provider is ready

freeagent run "Build a responsive landing page in ./site and preview it"
freeagent run "Create a Telegram bot in ./bot that echoes messages"
freeagent scaffold game my-game
```

The `.env` file is loaded automatically. You can also export the key directly.

## Free model options (pick one)

| Provider | Env var | Get a free key | Card? |
|---|---|---|---|
| **OpenRouter** (recommended) | `OPENROUTER_API_KEY` | https://openrouter.ai/keys | No |
| Google Gemini | `GEMINI_API_KEY` | https://aistudio.google.com/apikey | No |
| Groq | `GROQ_API_KEY` | https://console.groq.com/keys | No |
| Cerebras | `CEREBRAS_API_KEY` | https://cloud.cerebras.ai | No |
| Mistral | `MISTRAL_API_KEY` | https://console.mistral.ai | No |
| Ollama (local) | *(none)* | https://ollama.com | No |

`openrouter/free` is the default: it auto-selects an available free model with
tool calling and a large context window. See the live list anytime with:

```bash
freeagent models --refresh
```

Do **not** enable billing on these accounts if you want a hard zero-cost
guarantee. Free tiers rate-limit instead of charging.

## What it can do

The agent has shell, file-editing, and task-tracking tools, plus domain
playbooks that load into its system prompt:

- **Websites** — static or Vite/React, responsive and accessible, free hosting.
- **Mobile apps** — Expo / React Native, run free via Expo Go.
- **Telegram bots** — python-telegram-bot, long polling, free Bot API.
- **Games** — HTML5 canvas or pygame, deploy on GitHub Pages.
- **Code** — write, debug, and test with a disciplined reproduce-fix-test loop.
- **GitHub** — branch, commit, PR, issues, CI via the `gh` CLI (`GITHUB_TOKEN`
  is injected into the workspace).
- **Automation** — GitHub Actions cron or local cron/systemd timers.
- **Documents** — read PDF, DOCX, XLSX, CSV/TSV and TXT files from the project
  with `document_detect`, `document_extract` and `document_structure`. Parsing is
  local and stdlib-only, bounded by size/pages/sheets/time, and the text comes
  back quoted as untrusted data (see [`docs/documents.md`](docs/documents.md)).

## Starter templates

```bash
freeagent scaffold website      ./my-site
freeagent scaffold game         ./my-game
freeagent scaffold telegram-bot ./my-bot
freeagent scaffold mobile-app   ./my-app
freeagent scaffold automation   ./my-automation
```

Each template is runnable and documents its free deploy path.

## Telegram bot

Step-by-step launch (Russian): [`docs/telegram-taskcloud-setup.md`](docs/telegram-taskcloud-setup.md).

The bot is a front-end for the same engine, not a second one. It logs in to the
Free-Ares REST API, creates projects and starts normal runs, then streams the
run events back to the chat.

```bash
# terminal 1 — the existing web platform / API
freeagent serve --port 8000 --data-dir ./data

# terminal 2 — the bot
export TELEGRAM_BOT_TOKEN="123456:ABC..."          # @BotFather
export FREEAGENT_TELEGRAM_ALLOWED_IDS="123456789"  # your numeric ID, comma-separated
export FREEAGENT_API_PASSWORD="..."                # same as FREEAGENT_ADMIN_PASSWORD
freeagent telegram --api-url http://127.0.0.1:8000
```

If `FREEAGENT_API_PASSWORD` is empty, the bot reads the `admin:password` line
from `$FREEAGENT_DATA_DIR/admin-password.txt` (mode 0600). With an empty
allowlist the bot refuses to start: it is a personal bot, not a public one.

Commands: `/start`, `/new`, `/plan`, `/status`, `/projects`, `/files`, `/models`,
`/computer`, `/cancel`, `/help`, plus `/model`, `/resume`, `/use`, `/download`,
`/run <cmd>` (local project shell), `/cloud <cmd>` (cloud VM shell) and
`/github read|write|push` (GitHub permissions).
Plain text is a task. Documents and photos are saved into the current project;
a caption becomes the task goal. Progress, the chosen free model, changed
files and the cloud HTTPS preview are edited into one message.

## Cloud computer (TaskCloud or E2B)

Step-by-step launch (Russian): [`docs/telegram-taskcloud-setup.md`](docs/telegram-taskcloud-setup.md)
for TaskCloud, and [`docs/e2b-cloud-setup.md`](docs/e2b-cloud-setup.md) for E2B.

When a cloud key is configured, every project gets a persistent Ubuntu microVM.
TaskCloud remains the default (`TASKCLOUD_API_KEY`, free plan: 4 vCPU, 8 GB RAM,
50 GB). Set `FREEAGENT_CLOUD_BACKEND=e2b` (or provide only `E2B_API_KEY`) to use
the official E2B SDK instead. The agents see the same eleven extra tools either way:

| Tool | Purpose |
|---|---|
| `cloud_status` | state, free hours left, preview URLs |
| `cloud_sync` / `cloud_pull` | copy the local project to/from `/home/user/app` |
| `cloud_exec` | install dependencies, run tests, start servers (root via sudo) |
| `cloud_write_file` / `cloud_read_file` / `cloud_list_files` | remote files |
| `cloud_start_server` | background server + public HTTPS URL |
| `cloud_expose_port` | publish any port as a public HTTPS URL |
| `cloud_logs` | command history / output of a background command |
| `cloud_pause` | stop the free-hour clock (auto-pause also runs) |

```bash
freeagent cloud status                 # account, free hours, limits
freeagent cloud status -p ./projects/demo
freeagent cloud pause  -p ./projects/demo
```

Cost and safety rules, all enforced in code:

- TaskCloud: only the free plan is used. A `starter`/`team`/`enterprise` plan is
  refused unless `TASKCLOUD_ALLOW_PAID=1` is set explicitly. Always
  `size=default`, `always_on=false`, auto-pause on (`120 s` idle by default),
  and a 7-day TTL.
- E2B: sandbox pauses on timeout instead of being killed, the session defaults
  to 1 hour, and a separate local meter (`E2B_FREE_HOURS=20`) refuses new
  sandboxes when the budget is gone. No paid plan is started automatically.
- A local, restart-safe meter counts running seconds; TaskCloud also merges
  `GET /limits.free_hours_remaining`. Both backends refuse to start below a
  `TASKCLOUD_RESERVE_HOURS` reserve (0.25 h by default).
- A session longer than the provider limit is stopped (`TASKCLOUD_MAX_SESSION_MINUTES`
  for TaskCloud, `E2B_SESSION_SECONDS` for E2B); the VM auto-pauses when idle
  and wakes on the next tool call.
- The server pauses every known VM on shutdown.

## Models: your ChatGPT first, free models as backup

Free-Ares runs on free models only. If you want your own ChatGPT model to lead,
connect the **official OpenAI API** (a ChatGPT subscription alone does not grant
API access):

```bash
export OPENAI_API_KEY=sk-...                # official key, billed per token
export FREEAGENT_ALLOW_PAID_PRIMARY=1       # explicit consent to billed calls
```

The router then uses `openai/gpt-4o-mini` (or `FREEAGENT_PRIMARY_MODEL`) first
and switches to the free chain on quota, timeout, auth or provider errors,
keeping the same plan, files and transcript. Without the opt-in variable the key
is ignored and every paid id is refused. Details, limits and the list of allowed
ids: [`docs/ai-providers.md`](docs/ai-providers.md).

## Free-model routing and quota

Every model id passes `assert_free_model`; only `*:free`, `openrouter/free`,
the built-in free list and local `ollama/*` are accepted. The router picks a
model per role from the live OpenRouter zero-price catalog (cached 24 h),
prefers the role's hints, records failures, and the executor retries with a
different free model before escalating to the Lead agent.

A persisted daily counter (`FREEAGENT_DAILY_REQUESTS`, default 50) refuses new
runs and further steps when the free tier is exhausted, so a project cannot
burn the whole day's quota by accident. The model actually used is stored in
the run report, shown by `/status`, and included in the Telegram final message.

## End-to-end flow

```
Telegram ──► Free-Ares REST API ──► multi-agent orchestrator
                                        │
                          ┌─────────────┼──────────────┐
                          ▼             ▼              ▼
                    free models    local workspace   cloud VM
                    (OpenRouter)   (files, git)      (deps, tests, server)
                                        │              │
                                        └──► GitHub ◄──┘
                                               │
                                    public HTTPS preview
```

The acceptance test `tests/test_integration_telegram_flow.py` runs this whole
path with a scripted model and a fake cloud transport: a Telegram message
starts a run, agents write files, sync them to the VM, install dependencies,
run tests, start a server, and the bot reports the free model and the
public preview URL.

## Documentation

- [`docs/architecture.md`](docs/architecture.md) — слои, поток задачи, где что
  хранится, инварианты и API.
- [`docs/run.md`](docs/run.md) — установка, переменные окружения, запуск
  сервера/бота/CLI, резервные копии, диагностика и честные ограничения.
- [`docs/ai-providers.md`](docs/ai-providers.md) — бесплатные провайдеры и
  платная основная модель по желанию.
- [`docs/browser.md`](docs/browser.md), [`docs/documents.md`](docs/documents.md),
  [`docs/deployment.md`](docs/deployment.md),
  [`docs/hosting-storage.md`](docs/hosting-storage.md),
  [`docs/e2b-cloud-setup.md`](docs/e2b-cloud-setup.md),
  [`docs/telegram-taskcloud-setup.md`](docs/telegram-taskcloud-setup.md).

## Commands

```bash
freeagent run "<task>"        # run the SDK agent on a task (flags may go anywhere)
freeagent mini "<task>"       # run the standalone loop (no SDK, stdlib only)
freeagent models [--refresh]  # list allowed free models / live OpenRouter list
freeagent doctor              # check python, SDK, git, gh, node, providers
freeagent scaffold <kind> <dir> [--force]
freeagent serve [--host H] [--port P] [--data-dir DIR]   # web platform
freeagent telegram [--api-url URL] [--allowed-ids IDS]    # Telegram bot
freeagent cloud [status|ensure|pause] [-p DIR] [--backend auto|taskcloud|e2b]
```

`run` flags: `-w/--workspace`, `-m/--model`, `--budget`, `--temperature`,
`--allow-unknown-model`.

## Minimal engine (`freeagent mini`)

A second, self-contained engine with its own tool-calling loop and **no SDK
dependency** — only the Python standard library. It is the smallest path from a
task to a verified result, and it isolates the OpenRouter wiring for debugging.

```bash
freeagent mini "create calc.py with tests, run them, show the output" -w ./demo
```

Flags: `-w/--workspace`, `-m/--model` (must pass the free guard, e.g.
`vendor/model:free`), `--max-steps` (default 12), `--timeout` (wall clock,
default 900 s), `--temperature`, `-v/--verbose`.

How it works:

1. `mini/client.py` posts to OpenRouter `/chat/completions`. Every model id goes
   through the same `assert_free_model` guard, so a paid id raises before any
   request is sent. 429/5xx are retried with bounded backoff; reported cost is
   accumulated per run.
2. `mini/tools.py` exposes `write_file`, `read_file`, `edit_file`, `list_files`,
   `run_command`. Paths are resolved inside the workspace root and escapes are
   rejected; commands run with the workspace as cwd, a timeout, a denylist, and
   an environment stripped of API keys.
3. `mini/loop.py` runs request → analyse → tool call → result → next step. It
   stops on a final answer, `--max-steps`, the wall-clock limit, the same tool
   call repeated more than twice, or too many failing tool calls.
4. Transcripts land in `<workspace>/.freeagent/runs/<UTC timestamp>/`
   (`transcript.json`, `result.md`) with secret values redacted.

## GitHub integration (`freeagent mini`)

GitHub access is part of the mini engine and is driven by `GITHUB_TOKEN`
(a fine-grained token with **Contents** and **Administration** write access for
anything that creates files or repositories). The token is never printed, never
placed on a git command line, and is scrubbed from every tool result and log.

### Access levels

| Mode | What it allows |
|---|---|
| `read` (default) | listing repos, reading files and trees, listing branches |
| `write` | + creating repositories, writing files, creating branches, local commits |
| `push` | + pushing commits to GitHub |

```bash
freeagent mini "list my repositories and summarise the freeagent repo" -w ./work
freeagent mini "save this project as a new private repo" -w ./work --github-mode push
FREEAGENT_GITHUB_MODE=write freeagent mini "..."        # alternative to the flag
```

### Tools

| Tool | Mode | Confirmation |
|---|---|---|
| `github_whoami` | read | — |
| `github_list_repos` | read | — |
| `github_repo_tree` | read | — |
| `github_read_file` | read | — |
| `github_list_branches` | read | — |
| `git_status`, `git_diff` | read | — |
| `github_create_branch` | write | — |
| `git_create_branch` | write | — |
| `git_commit` | write | — |
| `github_write_file` | write | `confirm=true` only to overwrite an existing file |
| `github_create_repo` | write | always `confirm=true` |
| `git_push` | push | always `confirm=true` |
| `github_save_project` | push | always `confirm=true` |

`github_save_project` is the "save my work" tool: it creates the repository if
needed (`auto_init=false` so the first push is not rejected), initialises git,
commits everything, sets the remote and pushes.

### Safety rules

- Nothing is deleted: there is no delete/force-delete tool at all.
- Overwriting an existing file needs `confirm=true`; the current content is
  replaced, and the message says so.
- Pushing needs `--github-mode push` **and** `confirm=true`.
- `--github-mode write` is not implied by anything; the default is read-only.
- Force push is possible only with an explicit `force=true` on `git_push`.

## Multi-agent platform (`freeagent orchestrate`)

A goal is decomposed into tasks, each task is executed by a specialist agent in a
shared workspace, and every result is verified independently before the DAG
advances. All models are free OpenRouter `:free` models; the run stops at a
request/time/cost budget instead of overspending.

```
                        ┌──────────────┐
    goal ──────────────▶│ Orchestrator │
                        └──────┬───────┘
          ┌──────────────┬─────┴──────┬────────────────┐
          ▼              ▼            ▼                ▼
    ┌───────────┐ ┌────────────┐ ┌──────────┐ ┌──────────────┐
    │  Planner  │ │  Registry  │ │  Router  │ │  Resources   │
    │ template/ │ │ 10 roles,  │ │ free-only│ │ requests,    │
    │   llm     │ │ extensible │ │ + hints  │ │ time, $,     │
    └─────┬─────┘ └─────┬──────┘ └────┬─────┘ │ concurrency  │
          └─────────────┴──────┬──────┴───────┴──────┬───────┘
                               ▼                     │
                     ┌───────────────────┐           │
                     │ Execution Engine  │◀──────────┘
                     │ DAG levels +      │
                     │ asyncio.gather    │
                     └─────────┬─────────┘
             ┌─────────────────┼──────────────────┐
             ▼                 ▼                  ▼
     ┌──────────────┐  ┌─────────────┐   ┌──────────────┐
     │ AgentRuntime │  │ Verification│   │   Recovery   │
     │ model + tools│  │ checks,     │   │ retry →      │
     │ shared ws    │  │ optional LLM│   │ model → lead │
     └──────┬───────┘  └─────────────┘   └──────────────┘
            │
   ┌────────┴───────────┬───────────────┬────────────────┐
   ▼                    ▼               ▼                ▼
Workspace          MessageBus     ProjectMemory     StateStore
shared files,      task/result/   JSONL history     resume-safe
per-agent scratch  review/alerts  of decisions      snapshot
```

| Component | Module | Responsibility |
|---|---|---|
| Orchestrator | `platform/orchestrator.py` | wires everything, runs a goal, saves state |
| Agent Registry | `platform/registry.py`, `roles.py` | 10 built-in specialists, validated registration |
| Model Router | `platform/router.py` | free-only catalog, role hints, failure-aware choice |
| Communication | `platform/messaging.py` | task/result/review/alert messages, persisted |
| Shared workspace | `platform/workspace.py` | one project tree, private scratch per agent, escape guard |
| Execution engine | `platform/executor.py` | DAG levels, parallel levels, blocking on failure |
| Verification | `platform/verification.py` | file/command/min-files checks + optional LLM critic |
| Recovery | `platform/recovery.py` | fallback model → retry → escalate to Lead → abort |
| Project memory | `platform/memory.py` | append-only decisions and results |
| Resources | `platform/resources.py` | request, wall-clock, cost and concurrency caps |
| Persistence | `platform/state.py` | atomic state snapshot for `--resume` |

### Roles

`lead`, `backend`, `frontend`, `mobile`, `game`, `design` (UI/UX), `research`,
`qa`, `security`, `devops`. Each role is a data object (`AgentSpec`) with its own
prompt, allowed tools, model hints and step budget.

### Usage

```bash
# plan only, nothing executed
freeagent orchestrate "build a todo REST API with deploy notes" -p ./demo --dry-run

# real run: 12 model requests max, 2 agents in parallel, 3 steps per task
freeagent orchestrate "build a temperature module with a pytest test" \
  -p ./demo --max-requests 12 --max-steps 3 --parallel 2

# resume an interrupted project, add an independent LLM review pass
freeagent orchestrate "..." -p ./demo --resume --critic
```

### Execution rules

- Levels of the dependency graph run in parallel; a failed task blocks its
  dependents and the rest of that branch.
- A task succeeds only if the agent finishes **and** its acceptance checks pass.
  Tasks without acceptance criteria are reported as `unverified`, not "ok".
- If a model stalls at the step limit but the artifacts satisfy the acceptance
  checks, the task counts as done and says so in the summary.
- `confirm=true` semantics from the GitHub tools still apply: the platform cannot
  push or create repositories without an explicitly confirmed tool call.

### Files a run leaves behind

```
<project>/.freeagent/platform/
  state.json                # tasks, results, status (used by --resume)
  memory.jsonl              # plan, results, failures, decisions, messages
  transcripts/<task>-<agent>.jsonl   # every model step and tool output
<project>/.freeagent/cache/models.json  # 24h free-model catalog cache
```

### Extending

```python
from freeagent.platform import AgentSpec, Orchestrator, ProjectWorkspace, builtin_registry

registry = builtin_registry()
registry.register(AgentSpec(
    name="data", title="Data Engineer",
    system_prompt="You build data pipelines with the standard library.",
    tags=("data",),
))
orchestrator = Orchestrator(ProjectWorkspace("./demo"), registry=registry)
```

New checks implement `Check.run(root) -> CheckResult`; new planners implement
`plan(goal) -> list[Task]`. Neither requires touching the executor.

## Web platform (`freeagent serve`)

The orchestrator wrapped in a self-hosted product: FastAPI backend, React 19 SPA,
SQLite persistence and one sandboxed workspace per project.

```bash
pip install -r requirements.txt
cd web && npm install && npm run build     # builds into freeagent/server/static
cd .. && python -m freeagent serve --port 8000 --data-dir ./data
```

The admin password comes from `FREEAGENT_ADMIN_PASSWORD`; otherwise one is
generated into `data/admin-password.txt` (mode 0600) and never printed. Open
http://127.0.0.1:8000 and sign in as `admin`.

### What you get

- **Multi-project workspaces** — each project owns `data/projects/<id>/workspace`;
  file tools, terminal and preview are all scoped to it.
- **Live agent streaming** — plan, task and step events over SSE; the same events
  are stored in SQLite, so a reloaded page shows the full run history.
- **File explorer + editor** — tree, read/write, mkdir, rename, delete (needs
  `confirm`), upload/download, size caps, binary detection, syntax highlighting.
- **Restricted terminal** — program allowlist, no shell, path containment,
  per-command timeout that also kills silent processes, live output.
- **Preview** — starts `python -m http.server` (or your command) inside the
  workspace and reverse-proxies it under the app's own origin.
- **GitHub** — repositories, trees, files, branches, commits, diffs; commits
  require an explicit `confirm`; push stays disabled unless the write mode allows it.
- **Persistence and recovery** — runs, events, messages and settings live in
  SQLite. Runs left `running` by a crash are marked `interrupted` on startup and
  can be resumed without redoing finished tasks.
- **Budgets** — requests per run, wall clock, steps per task, concurrent runs and
  daily counters are enforced by the engine and shown in the dashboard.

### Security model

- Server-side sessions: HttpOnly + SameSite=Lax cookie (or `Authorization: Bearer`),
  scrypt password hashes, per-client login rate limit.
- Every file operation goes through `safe_join`, which resolves symlinks and
  rejects anything outside the project workspace.
- The terminal parses commands into argv and never uses a shell; `setsid` process
  groups mean Stop also kills children.
- Security headers (CSP, `X-Frame-Options`, `nosniff`) on every response.
- `OPENROUTER_API_KEY` and `GITHUB_TOKEN` are read on the server only. The API
  returns booleans and handles; a test asserts no secret ever appears in a response.

### API map

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/auth/login` | session cookie |
| GET/POST | `/api/projects` | list / create |
| POST | `/api/plan` | preview a plan (no project, no model requests) |
| POST | `/api/projects/{id}/runs` | start a run |
| GET | `/api/runs/{id}/events` | SSE stream |
| GET | `/api/runs/{id}/log` | recorded events as JSON |
| POST | `/api/runs/{id}/stop` | cooperative cancel |
| POST | `/api/projects/{id}/resume` \| `/retry` | continue after stop/failure |
| GET/PUT/POST | `/api/projects/{id}/file` \| `tree` \| `mkdir` \| `rename` \| `delete` \| `upload` \| `download` | files |
| POST | `/api/projects/{id}/terminal/execute` \| `terminal/stream` \| `terminal/stop` | terminal |
| POST | `/api/projects/{id}/preview/start` \| `stop` | preview |
| GET | `/api/models` \| `/api/models/budget` \| `/api/usage` | free catalog + budgets |
| GET/POST | `/api/github/...` | read repo data, commit with `confirm` |
| GET | `/api/cloud` | selected provider, account, plan and free hours |
| GET/POST | `/api/projects/{id}/cloud` \| `cloud/ensure` \| `cloud/exec` \| `cloud/pause` | VM status, wake, shell, sleep (TaskCloud or E2B) |
| GET/PUT | `/api/settings` | theme, model pin, GitHub mode, critic |

### Tests

`python -m pytest -q` runs the whole suite (300 tests) with no network access and
no API quota: model calls are scripted, everything else — orchestrator, executor,
workspace, verification, SSE, persistence, recovery — is real.

## Deploying Free-Ares (free tier)

The platform is a single container: FastAPI serves the API and the built SPA.

```bash
# local / any VPS
python -m freeagent serve --host 0.0.0.0 --port 8000 --data-dir ./data

# container
docker build -t free-ares . && docker run -p 8000:8000 \
  -e OPENROUTER_API_KEY -e FREEAGENT_ADMIN_PASSWORD -v freeares:/data free-ares
```

`render.yaml` is a ready Render blueprint (free instance type, Docker runtime).
Set `OPENROUTER_API_KEY` and `FREEAGENT_ADMIN_PASSWORD` as secrets; no paid plan
is needed. Render's free instance has an ephemeral disk, so SQLite data resets
on redeploy — attach a disk or point `FREEAGENT_DATA_DIR` at persistent storage
if you need long-lived projects. `PORT` and `FREEAGENT_HOST` are honoured, so
most PaaS free tiers work unchanged.

Health: `GET /api/health` → `{"status":"ok","product":"Free-Ares",...}`.

### Verifying the live agent

```bash
freeagent doctor --live          # one real free-model request; exit 1 if unavailable
FREEARES_URL=http://127.0.0.1:8000 FREEARES_PASSWORD=... python scripts/live_smoke.py
```

`live_smoke.py` logs in, creates a project, runs one real task end to end and
prints the status, the model of every agent and the files produced. It never
falls back to a paid model: if the free quota is used up it exits non-zero with
the reason.

## Adding a free provider

Edit `freeagent/models.py`:

1. Add a `FreeModel(...)` entry to `FREE_MODELS` (id, provider, env var, note).
2. If the provider prefix is new, add it to `_PREFIX_BY_PROVIDER` and
   `_ENV_BY_PROVIDER`.

The guard and auto-selection pick it up automatically.

## Project layout

```
freeagent/
  models.py     # free-model registry + zero-cost guard
  prompt.py     # core policy + playbook loader
  agent.py      # SDK Agent/Conversation wiring
  cli.py        # run / mini / models / doctor / scaffold
  platform/     # multi-agent orchestration (see below)
  server/       # web platform: FastAPI app, jobs, sandbox, SQLite (see below)
  mini/         # standalone engine: own loop, no SDK
    client.py       # OpenRouter chat/completions + retries + cost
    tools.py        # sandboxed file/command tools (+ optional GitHub group)
    loop.py         # bounded agent loop + transcript saving
    safety.py       # secret redaction + env hygiene
    github.py       # GitHub REST client + read/write/push policy
    gitlocal.py     # local git: status, diff, commit, branch, push
    github_tools.py # GitHub tools, schemas, confirmations
  documents/    # read-only PDF/DOCX/XLSX/CSV/TXT analysis + agent tools
  playbooks/    # per-domain guidance injected into the prompt
  templates/    # runnable starter projects
web/            # React + TypeScript SPA (builds into freeagent/server/static)
tests/          # guard, prompt, CLI, scaffold, SDK wiring, mini engine, GitHub,
                # platform orchestration and the web platform
```

## Honest limitations

- You must supply at least one free API key, or run Ollama locally. Without a
  key, only `models`, `doctor`, and `scaffold` work.
- Free tiers are rate-limited and can be slow; very large tasks may need retries.
  OpenRouter allows 50 free-model requests per account per day. When that is
  used up the run stops with a clear message (`freeagent doctor --live` tells
  you if free models answer right now); no paid model is ever called, and the
  project can be resumed after the reset.
- Free models are less capable than frontier paid models. Keep tasks scoped.
- Publishing to the Apple App Store / Google Play needs paid developer accounts
  (the one inherently paid step). The agent will flag this and never pay it.

## Troubleshooting

- `No free provider is configured` — add a key to `.env` or run `ollama serve`.
- `... needs OPENROUTER_API_KEY` — the selected model's provider has no key.
- Rate limit / 429 — switch provider with `-m`, or wait for the free quota.
- `gh` auth errors — set `GITHUB_TOKEN` in `.env` (fine-grained, `repo` scope).
