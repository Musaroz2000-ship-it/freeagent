# Playbook: Telegram bots

## Setup (free)
- Create a bot with @BotFather, get the token. The Bot API is free.
- Python: `pip install "python-telegram-bot>=21"`. Async handlers.

## Implementation
- Long polling is simplest and needs no public server or domain:
  `Application.builder().token(TOKEN).build()` then `run_polling()`.
- Use webhooks only when hosting on a free web host (Cloudflare Workers,
  Fly.io free allowance, Render free web service — note cold starts).
- Read the token from an environment variable, never hardcode it.
- Add `/start`, `/help`, and clear error handling. Validate user input.
- Respect rate limits: avoid spamming `send_message`; batch or throttle.

## Verify
- Run locally and test with the real bot in Telegram.
- Add a small unit test for pure helper functions.

## Deploy for free
- Local machine or any free VM. For always-on, a free web service with a
  webhook is more reliable than polling. Never add a paid plan.
