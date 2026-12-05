"""Small persisted state for the Telegram bot (offset, current project, run)."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any


class ChatState:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {"offset": None, "chats": {}}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._state.update(data)
                self._state.setdefault("chats", {})
        except (OSError, json.JSONDecodeError):
            pass

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._state, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    @property
    def offset(self) -> int | None:
        with self._lock:
            return self._state.get("offset")

    def set_offset(self, offset: int | None) -> None:
        with self._lock:
            self._state["offset"] = offset
            self._save()

    def chat(self, chat_id: int | str) -> dict[str, Any]:
        with self._lock:
            return dict(self._state.get("chats", {}).get(str(chat_id), {}))

    def update(self, chat_id: int | str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            chats = self._state.setdefault("chats", {})
            item = dict(chats.get(str(chat_id), {}))
            item.update(fields)
            item["updated_at"] = time.time()
            chats[str(chat_id)] = item
            self._save()
            return dict(item)
