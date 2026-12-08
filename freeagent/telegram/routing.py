"""Chat/task routing for plain Telegram messages.

Only an explicit build-or-change request starts the development pipeline:
a wrong chat answer costs one free request, a wrong run writes files and
spends the whole daily free quota. Anything ambiguous stays a chat.
"""

from __future__ import annotations

import re

CHAT = "chat"
TASK = "task"

# "как создать сайт?" is a question, not a build order
_QUESTION_RE = re.compile(
    r"^(как|какой|какая|какие|каково|что|чем|кто|где|когда|почему|зачем|сколько|"
    r"можно ли|расскажи|объясни|подскажи|help|what|who|how|why|when|where)\b",
    re.IGNORECASE,
)

_TASK_VERB_RE = re.compile(
    r"\b(созда\w*|сдела\w*|напиш\w*|напис\w*|разработ\w*|постро\w*|сгенерир\w*|"
    r"исправ\w*|добав\w*|удал\w*|обнов\w*|переимен\w*|рефактор\w*|реализу\w*|"
    r"допиш\w*|дополн\w*|передела\w*|сверста\w*|задепло\w*|запусти\w*|установ\w*|"
    r"настро\w*|create|build|implement|fix|write|add|remove|refactor|deploy)\b",
    re.IGNORECASE,
)

_TASK_OBJECT_RE = re.compile(
    r"\b(сайт\w*|лендинг\w*|приложени\w*|игр\w*|бот\w*|скрипт\w*|код\w*|программ\w*|"
    r"api|сервер\w*|парсер\w*|модул\w*|функци\w*|тест\w*|файл\w*|проект\w*|"
    r"интерфейс\w*|верстк\w*|вёрстк\w*|зависимост\w*|баз[ауы] данных|бд|ошибк\w*|bug\w*|"
    r"website|site|landing|app|game|bot|script|code)\b",
    re.IGNORECASE,
)


def classify_message(text: str) -> str:
    """Return ``TASK`` only for an explicit build-or-change request."""
    lowered = (text or "").strip()
    if not lowered or _QUESTION_RE.match(lowered):
        return CHAT
    if _TASK_VERB_RE.search(lowered) and _TASK_OBJECT_RE.search(lowered):
        return TASK
    return CHAT
