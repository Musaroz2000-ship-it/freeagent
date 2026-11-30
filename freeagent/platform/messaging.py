"""Message bus used for task hand-off, results, reviews and decisions."""

from __future__ import annotations

from typing import Any

from .memory import ProjectMemory
from .task import Message, MessageKind


class MessageBus:
    """In-memory bus with optional persistence into project memory."""

    def __init__(self, memory: ProjectMemory | None = None) -> None:
        self.memory = memory
        self._messages: list[Message] = []

    def publish(self, message: Message) -> Message:
        self._messages.append(message)
        if self.memory is not None:
            payload = message.to_dict()
            payload["message_kind"] = payload.pop("kind")
            self.memory.record("message", **payload)
        return message

    def send(self, sender: str, recipient: str, kind: MessageKind, body: str, task_id: str | None = None) -> Message:
        return self.publish(Message(sender=sender, recipient=recipient, kind=kind, body=body, task_id=task_id))

    def inbox(self, recipient: str) -> list[Message]:
        return [m for m in self._messages if m.recipient == recipient]

    def drain(self, recipient: str) -> list[Message]:
        taken = self.inbox(recipient)
        self._messages = [m for m in self._messages if m.recipient != recipient]
        return taken

    def transcript(self) -> list[dict[str, Any]]:
        return [m.to_dict() for m in self._messages]

    def __len__(self) -> int:
        return len(self._messages)
