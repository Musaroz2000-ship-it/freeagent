"""A minimal, free Telegram bot using long polling.

1. Create a bot with @BotFather and copy the token.
2. export TELEGRAM_BOT_TOKEN=...
3. pip install -r requirements.txt
4. python bot.py
"""

from __future__ import annotations

import os

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

HELP_TEXT = (
    "I am a free example bot.\n"
    "/start - say hello\n"
    "/help - show this message\n"
    "Send any text and I will echo it."
)


def require_token() -> str:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN (get one from @BotFather).")
    return token


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Hi! I am running on the free Telegram Bot API.")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP_TEXT)


async def echo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(update.message.text)


def build_application(token: str) -> Application:
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, echo))
    return app


def main() -> None:
    build_application(require_token()).run_polling()


if __name__ == "__main__":
    main()
