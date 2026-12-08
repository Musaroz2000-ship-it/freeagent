"""Stateless chat mode: one free-model answer, no project and no run.

The Telegram front-end sends greetings, capability and model questions here so
they never start the development pipeline.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..ai.client import ProviderError
from ..ai.health import attach_health
from ..ai.journal import attach_journal
from ..models import FreeModelError, assert_free_model, auto_select_model
from ..platform.orchestrator import default_client_factory
from ..platform.resources import attach_attempt_meter
from ..platform.router import DEFAULT_MODEL
from ..platform.task import ResourceExhausted
from .deps import Services, get_current_user, services

router = APIRouter(prefix="/api/chat", tags=["chat"])

SYSTEM_PROMPT = (
    "Ты Free-Ares — ассистент в Telegram, который работает только на бесплатных моделях.\n"
    "Отвечай по-русски, кратко и по делу, без списков ради списка.\n"
    "Ты умеешь: отвечать на вопросы, объяснять, помогать с идеями. Разработку проекта "
    "(сайт, приложение, игра, бот, код) запускает отдельный режим — ты сам её не запускаешь "
    "и файлов не создаёшь.\n"
    "Никогда не придумывай название модели, на которой работаешь: точный идентификатор "
    "пользователю сообщает система."
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    history: list[dict[str, str]] = Field(default_factory=list, max_length=20)


def _chat_model(svc: Services) -> str:
    pinned = svc.db.get_setting("model_pin") or None
    if pinned:
        try:
            assert_free_model(pinned)
        except FreeModelError:
            pinned = None
        if pinned:
            return pinned

    from ..ai.providers import provider_id_for, provider_ready

    try:
        if provider_ready(provider_id_for(DEFAULT_MODEL)):
            return DEFAULT_MODEL
    except Exception:
        pass
    try:
        return auto_select_model()
    except Exception:
        return DEFAULT_MODEL


@router.post("")
def chat(body: ChatRequest, user: dict = Depends(get_current_user), svc: Services = Depends(services)):
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is empty")
    try:
        svc.runs.quota.check()
    except ResourceExhausted as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from None

    model = _chat_model(svc)
    factory = svc.runs.client_factory or default_client_factory
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.extend(body.history[-10:])
    messages.append({"role": "user", "content": message})
    client = factory(model)
    metered = attach_attempt_meter(client, lambda: svc.runs.quota.consume(1))
    health = getattr(svc.runs, "health", None)
    if health is not None:
        attach_health(client, health)
    journal = getattr(svc.runs, "journal", None)
    if journal is not None:
        attach_journal(
            client, journal, run_id=None, task_id="chat", agent="chat", role="chat", model=model
        )
    try:
        result = client.chat(messages)
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    if not metered:
        svc.runs.quota.consume(1)

    reply = str((result.message or {}).get("content") or "").strip()
    return {
        "reply": reply,
        "model": result.model,
        "requested_model": model,
        "policy": "free-only",
    }
