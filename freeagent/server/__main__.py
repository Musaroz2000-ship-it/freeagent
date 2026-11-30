"""`python -m freeagent.server` — run the platform with uvicorn."""

from __future__ import annotations

import uvicorn

from .app import create_app
from .config import ServerConfig


def main() -> None:
    config = ServerConfig.from_env()
    config.ensure_dirs()
    app = create_app(config)
    uvicorn.run(app, host=config.host, port=config.port, log_level="info")


if __name__ == "__main__":
    main()
