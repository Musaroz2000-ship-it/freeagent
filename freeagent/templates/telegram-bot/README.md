# Telegram bot starter

Free forever: the Telegram Bot API costs nothing.

## Create the bot
1. Open Telegram, message **@BotFather**, run `/newbot`, pick a name.
2. Copy the token it gives you.

## Run locally
```bash
export TELEGRAM_BOT_TOKEN=123456:abc...
pip install -r requirements.txt
python bot.py
```
Then message your bot in Telegram. Long polling needs no public server.

## Deploy for free
- Keep it running on your own machine or a free VM.
- For always-on hosting, use a free web service (e.g. Render free web service)
  and switch to a webhook. Never add a paid plan.

## Next steps
Add real commands, validate input, and store state in a free database
(e.g. SQLite on disk) if needed.
