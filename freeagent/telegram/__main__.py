"""Run the Telegram bot: ``python -m freeagent.telegram``."""

from __future__ import annotations

import sys

from .api import FreeAgentAPI
from .bot import BotConfig, TelegramBot
from .client import TelegramClient


def main() -> int:
    config = BotConfig.from_env()
    try:
        config.validate()
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    telegram = TelegramClient(config.token)
    api = FreeAgentAPI(
        config.api_url,
        username=config.username,
        password=config.password,
        timeout=config.request_timeout,
    )
    try:
        api.health()
    except Exception as exc:
        print(f"warning: Free-Ares API is not reachable yet: {exc}", file=sys.stderr)
    bot = TelegramBot(telegram, api, config)
    print(f"Free-Ares Telegram bot polling {config.api_url}")
    bot.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
