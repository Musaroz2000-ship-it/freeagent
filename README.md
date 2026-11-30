# freeagent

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

## Starter templates

```bash
freeagent scaffold website      ./my-site
freeagent scaffold game         ./my-game
freeagent scaffold telegram-bot ./my-bot
freeagent scaffold mobile-app   ./my-app
freeagent scaffold automation   ./my-automation
```

Each template is runnable and documents its free deploy path.

## Commands

```bash
freeagent run "<task>"        # run the agent on a task (flags may go anywhere)
freeagent models [--refresh]  # list allowed free models / live OpenRouter list
freeagent doctor              # check python, SDK, git, gh, node, providers
freeagent scaffold <kind> <dir> [--force]
```

`run` flags: `-w/--workspace`, `-m/--model`, `--budget`, `--temperature`,
`--allow-unknown-model`.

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
  cli.py        # run / models / doctor / scaffold
  playbooks/    # per-domain guidance injected into the prompt
  templates/    # runnable starter projects
tests/          # guard, prompt, CLI, scaffold, SDK wiring
```

## Honest limitations

- You must supply at least one free API key, or run Ollama locally. Without a
  key, only `models`, `doctor`, and `scaffold` work.
- Free tiers are rate-limited and can be slow; very large tasks may need retries.
- Free models are less capable than frontier paid models. Keep tasks scoped.
- Publishing to the Apple App Store / Google Play needs paid developer accounts
  (the one inherently paid step). The agent will flag this and never pay it.

## Troubleshooting

- `No free provider is configured` — add a key to `.env` or run `ollama serve`.
- `... needs OPENROUTER_API_KEY` — the selected model's provider has no key.
- Rate limit / 429 — switch provider with `-m`, or wait for the free quota.
- `gh` auth errors — set `GITHUB_TOKEN` in `.env` (fine-grained, `repo` scope).
