"""Small Telegram Bot API client (stdlib only).

The bot token is only ever placed in the request URL, never in logs or in text
returned to a user. Tests inject a fake transport, so no network is needed.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable, Mapping

API_BASE = "https://api.telegram.org"
Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, Mapping[str, str], bytes]]
MAX_MESSAGE = 4096


class TelegramError(RuntimeError):
    def __init__(self, message: str, *, status: int = 0, code: str = "", retry_after: float = 0.0) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after


class TelegramClient:
    def __init__(
        self,
        token: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = 70.0,
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.token = token if token is not None else os.getenv("TELEGRAM_BOT_TOKEN", "")
        self.base_url = (base_url or os.getenv("TELEGRAM_API_BASE") or API_BASE).rstrip("/")
        self.timeout = timeout
        self._transport = transport or self._http_transport
        self._sleep = sleep

    @property
    def configured(self) -> bool:
        return bool(self.token)

    def _url(self, method: str) -> str:
        if not self.token:
            raise TelegramError("TELEGRAM_BOT_TOKEN is not set")
        return f"{self.base_url}/bot{self.token}/{method}"

    def call(
        self,
        method: str,
        payload: dict[str, Any] | None = None,
        *,
        files: dict[str, tuple[str, bytes]] | None = None,
        timeout: float | None = None,
    ) -> Any:
        headers = {"Accept": "application/json"}
        body: bytes | None = None
        if files:
            body, content_type = _multipart(payload or {}, files)
            headers["Content-Type"] = content_type
        elif payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        status, response_headers, raw = self._transport(method, self._url(method), headers, body)
        try:
            data = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        except json.JSONDecodeError:
            data = {}
        if status == 429:
            retry_after = float(
                ((data.get("parameters") or {}).get("retry_after") if isinstance(data, dict) else 0) or 1
            )
            raise TelegramError(
                "Telegram rate limit; retry later", status=status, code="rate_limited", retry_after=retry_after
            )
        if status >= 400 or not (isinstance(data, dict) and data.get("ok")):
            description = (data.get("description") if isinstance(data, dict) else "") or f"HTTP {status}"
            raise TelegramError(str(description), status=status, code=str((data or {}).get("error_code", "")))
        return data.get("result")

    def _http_transport(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, Mapping[str, str], bytes]:
        # `method` is the Telegram method name (or "GET" for file downloads), never
        # an HTTP verb: api.telegram.org answers anything but GET/POST with 400.
        verb = "POST" if body is not None else "GET"
        request = urllib.request.Request(url, data=body, headers=headers, method=verb)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers or {}), exc.read()
        except urllib.error.URLError as exc:
            raise TelegramError(f"Telegram network error: {exc.reason}") from None

    # -- updates ----------------------------------------------------------

    def get_updates(
        self,
        *,
        offset: int | None = None,
        timeout: int = 25,
        allowed_updates: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": timeout}
        if offset is not None:
            payload["offset"] = offset
        if allowed_updates is not None:
            payload["allowed_updates"] = allowed_updates
        result = self.call("getUpdates", payload, timeout=timeout + 10)
        return result or []

    # -- messages ---------------------------------------------------------

    def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
        disable_web_page_preview: bool = True,
        reply_to_message_id: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text[:MAX_MESSAGE],
            "disable_web_page_preview": disable_web_page_preview,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup
        if reply_to_message_id:
            payload["reply_to_message_id"] = reply_to_message_id
        try:
            return self.call("sendMessage", payload) or {}
        except TelegramError as exc:
            # The quoted message may be gone (deleted, too old); the answer still matters.
            if reply_to_message_id and "replied" in str(exc).lower():
                payload.pop("reply_to_message_id", None)
                return self.call("sendMessage", payload) or {}
            raise

    def edit_message_text(
        self,
        chat_id: int | str,
        message_id: int,
        text: str,
        *,
        parse_mode: str | None = "HTML",
        reply_markup: dict[str, Any] | None = None,
        disable_web_page_preview: bool = True,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text[:MAX_MESSAGE],
            "disable_web_page_preview": disable_web_page_preview,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self.call("editMessageText", payload) or {}

    def send_chat_action(self, chat_id: int | str, action: str = "typing") -> None:
        try:
            self.call("sendChatAction", {"chat_id": chat_id, "action": action})
        except TelegramError:
            pass

    def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:200]
        try:
            self.call("answerCallbackQuery", payload)
        except TelegramError:
            pass

    # -- files ------------------------------------------------------------

    def get_file(self, file_id: str) -> dict[str, Any]:
        return self.call("getFile", {"file_id": file_id}) or {}

    def download_file(self, file_path: str) -> bytes:
        if not self.token:
            raise TelegramError("TELEGRAM_BOT_TOKEN is not set")
        url = f"{self.base_url}/file/bot{self.token}/{urllib.parse.quote(file_path)}"
        status, _, raw = self._transport("GET", url, {"Accept": "application/octet-stream"}, None)
        if status >= 400:
            raise TelegramError(f"could not download file (HTTP {status})", status=status)
        return raw

    def send_document(
        self,
        chat_id: int | str,
        filename: str,
        data: bytes,
        *,
        caption: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"chat_id": chat_id}
        if caption:
            payload["caption"] = caption[:1000]
        return self.call("sendDocument", payload, files={"document": (filename, data)}) or {}

    def send_photo(self, chat_id: int | str, filename: str, data: bytes, *, caption: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"chat_id": chat_id}
        if caption:
            payload["caption"] = caption[:1000]
        return self.call("sendPhoto", payload, files={"photo": (filename, data)}) or {}


def _multipart(payload: dict[str, Any], files: dict[str, tuple[str, bytes]]) -> tuple[bytes, str]:
    boundary = f"----freeagent{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, value in payload.items():
        if isinstance(value, (dict, list)):
            value = json.dumps(value)
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    for key, (filename, data) in files.items():
        chunks.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"; "
                f"filename=\"{filename}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def split_text(text: str, limit: int = 3900) -> list[str]:
    """Split long output on line boundaries so Telegram accepts every part."""
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            parts.append(current)
            current = line
        else:
            current += line
    if current:
        parts.append(current)
    return parts or [text[:limit]]
