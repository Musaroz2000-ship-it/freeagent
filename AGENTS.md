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
python -m pytest -q         # 31 tests, no network or API key needed
freeagent doctor            # environment + provider check
freeagent models --refresh  # live OpenRouter free models
```

## Layout
- `freeagent/models.py` — free-model registry, guard, credentials, LLM factory.
- `freeagent/prompt.py` — core policy + loads `playbooks/*.md`.
- `freeagent/agent.py` — builds `Agent`, runs `Conversation`, injects secrets.
- `freeagent/cli.py` — argparse CLI (`run`, `models`, `doctor`, `scaffold`) and
  a tiny `.env` loader.
- `freeagent/playbooks/` — per-domain guidance (website, mobile, telegram, game,
  code-debug, github, automation). Packaged as package data.
- `freeagent/templates/` — runnable starter projects copied by `scaffold`.
- `tests/` — guard, prompt, CLI, scaffold, SDK-wiring tests.

## Conventions
- Tests must not require an API key or network. Use `monkeypatch` for env vars
  and `monkeypatch.setattr("freeagent.models._ollama_up", ...)`.
- Keep the free allowlist fail-closed. Add new providers to `FREE_MODELS` and
  the prefix/env maps in `models.py`.
- `run` task uses `nargs="+"` so flags may appear before or after the task.
- `Conversation` accepts `max_budget_per_run` (USD ceiling) and `secrets`
  (e.g. `GITHUB_TOKEN`).

## Notes
- No live LLM test is possible without a free provider key or local Ollama;
  verify wiring with a dummy key (`OPENROUTER_API_KEY=dummy`).
- `freeagent` also exists on PyPI; editable install shadows it, which is fine.
