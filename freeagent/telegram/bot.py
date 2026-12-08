"""Telegram front-end for the existing Free-Ares engine.

The bot is a thin client: it authenticates to the Free-Ares REST API, creates
projects and starts runs there. All planning, tools, free-model routing,
verification and cloud-computer access stay in the existing engine.
"""

from __future__ import annotations

import html
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .api import FreeAgentAPI, FreeAgentAPIError
from .client import TelegramClient, TelegramError, split_text
from .routing import CHAT, classify_message
from .state import ChatState

TERMINAL = {"done", "failed", "stopped", "interrupted"}
ACTIVE = {"queued", "running", "stopping"}

# Mirrors freeagent/server/projects.py:NAME_RE — the server answers 400 otherwise.
PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{0,79}$")
NEW_PROJECT_NAME = "new-project"
CLOUD_PROJECT_NAME = "freeagent-cloud"

HELP_TEXT = """\
<b>Free-Ares</b> — автономный агент на бесплатных моделях.

Просто отправьте задачу текстом, например:
<i>«Создай сайт с регистрацией, базой данных и админ-панелью»</i>

<b>Команды</b>
/start — помощь
/new [имя] — новый проект
/plan &lt;задача&gt; — показать план без запуска
/projects — проекты и выбор
/status — состояние текущей задачи
/files [путь] — файлы проекта
/models — бесплатные модели
/model &lt;id|auto&gt; — выбрать модель
/github [read|write|push] — режим GitHub
/computer — облачный Linux (TaskCloud или E2B)
/cloud &lt;команда&gt; — выполнить команду на облачном ПК
/run &lt;команда&gt; — выполнить команду в локальном проекте
/resume — продолжить последнюю задачу
/cancel — остановить задачу
/help — эта справка

Бот работает только для разрешённых Telegram ID. Модели — только <code>:free</code>.
"""


def esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=False)


def _parse_ids(raw: str | None) -> frozenset[int]:
    ids: set[int] = set()
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part:
            try:
                ids.add(int(part))
            except ValueError:
                continue
    return frozenset(ids)


def _resolve_password(data_dir: Path) -> str:
    for name in ("FREEAGENT_TELEGRAM_API_PASSWORD", "FREEAGENT_API_PASSWORD", "FREEAGENT_ADMIN_PASSWORD"):
        if os.getenv(name):
            return os.environ[name]
    path = Path(os.getenv("FREEAGENT_ADMIN_PASSWORD_FILE") or data_dir / "admin-password.txt")
    try:
        line = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if ":" in line:
        return line.split(":", 1)[1]
    return line


@dataclass
class BotConfig:
    token: str = ""
    api_url: str = "http://127.0.0.1:8000"
    username: str = "admin"
    password: str = ""
    allowed_ids: frozenset[int] = frozenset()
    data_dir: Path = Path("data")
    state_path: Path = Path("data/telegram-state.json")
    poll_timeout: int = 25
    progress_interval: float = 2.5
    max_run_minutes: float = 120.0
    default_project_name: str = "Telegram"
    request_timeout: float = 120.0

    @classmethod
    def from_env(cls) -> "BotConfig":
        data_dir = Path(os.getenv("FREEAGENT_DATA_DIR") or "data")
        state_path = Path(os.getenv("FREEAGENT_TELEGRAM_STATE") or data_dir / "telegram-state.json")
        return cls(
            token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            api_url=os.getenv("FREEAGENT_API_URL", "http://127.0.0.1:8000"),
            username=os.getenv("FREEAGENT_API_USER", "admin"),
            password=_resolve_password(data_dir),
            allowed_ids=_parse_ids(os.getenv("FREEAGENT_TELEGRAM_ALLOWED_IDS") or os.getenv("TELEGRAM_ALLOWED_IDS")),
            data_dir=data_dir,
            state_path=state_path,
            poll_timeout=int(os.getenv("FREEAGENT_TELEGRAM_POLL_TIMEOUT", "25")),
            progress_interval=float(os.getenv("FREEAGENT_TELEGRAM_PROGRESS_SECONDS", "2.5")),
            max_run_minutes=float(os.getenv("FREEAGENT_TELEGRAM_MAX_RUN_MINUTES", "120")),
            default_project_name=os.getenv("FREEAGENT_TELEGRAM_PROJECT", "Telegram"),
            request_timeout=float(os.getenv("FREEAGENT_TELEGRAM_API_TIMEOUT", "120")),
        )

    def validate(self) -> None:
        if not self.token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
        if not self.allowed_ids:
            raise RuntimeError(
                "FREEAGENT_TELEGRAM_ALLOWED_IDS is empty. Set your numeric Telegram ID; "
                "the bot refuses to run open to everyone."
            )
        if not self.password:
            raise RuntimeError(
                "No Free-Ares API password. Set FREEAGENT_API_PASSWORD or "
                "FREEAGENT_ADMIN_PASSWORD, or point FREEAGENT_DATA_DIR at the server data dir."
            )


class TelegramBot:
    def __init__(
        self,
        telegram: TelegramClient,
        api: FreeAgentAPI,
        config: BotConfig,
        *,
        state: ChatState | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.telegram = telegram
        self.api = api
        self.config = config
        self.state = state or ChatState(config.state_path)
        self._clock = clock
        self._lock = threading.RLock()
        self._watching: set[str] = set()

    # -- loop -------------------------------------------------------------

    def run_forever(self, stop_event: threading.Event | None = None) -> None:
        while stop_event is None or not stop_event.is_set():
            try:
                updates = self.telegram.get_updates(
                    offset=self.state.offset,
                    timeout=self.config.poll_timeout,
                    allowed_updates=["message", "callback_query"],
                )
            except TelegramError as exc:
                if stop_event is not None and stop_event.is_set():
                    break
                time.sleep(min(10.0, max(1.0, exc.retry_after or 2.0)))
                continue
            except Exception:
                time.sleep(2.0)
                continue
            self.handle_updates(updates)

    def poll_once(self, timeout: int = 0) -> int:
        updates = self.telegram.get_updates(
            offset=self.state.offset, timeout=timeout, allowed_updates=["message", "callback_query"]
        )
        self.handle_updates(updates)
        return len(updates)

    def handle_updates(self, updates: list[dict[str, Any]]) -> None:
        highest: int | None = None
        for update in updates:
            update_id = update.get("update_id")
            if isinstance(update_id, int):
                highest = update_id if highest is None else max(highest, update_id)
            try:
                self.handle_update(update)
            except TelegramError:
                pass
            except Exception as exc:  # never let one bad update kill the loop
                chat = self._chat_id(update)
                if chat is not None:
                    try:
                        self.telegram.send_message(chat, f"⚠️ Ошибка бота: {esc(type(exc).__name__)}")
                    except TelegramError:
                        pass
        if highest is not None:
            self.state.set_offset(highest + 1)

    def handle_update(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            self.handle_callback(update["callback_query"])
            return
        message = update.get("message") or update.get("edited_message")
        if message:
            self.handle_message(message)

    # -- messages ---------------------------------------------------------

    def handle_message(self, message: dict[str, Any]) -> None:
        chat_id = (message.get("chat") or {}).get("id")
        user_id = (message.get("from") or {}).get("id")
        if chat_id is None or user_id is None:
            return
        if not self._authorized(user_id):
            self.telegram.send_message(chat_id, "⛔ Доступ запрещён. Этот бот привязан к другому Telegram ID.")
            return

        document = message.get("document")
        photos = message.get("photo") or []
        if document or photos:
            self._handle_upload(chat_id, message)
            return

        text = (message.get("text") or message.get("caption") or "").strip()
        if not text:
            self.telegram.send_message(chat_id, HELP_TEXT)
            return
        try:
            if text.startswith("/"):
                self._handle_command(chat_id, text, message)
            elif classify_message(text) == CHAT:
                self._handle_chat(chat_id, text, message.get("message_id"))
            else:
                self._start_task(chat_id, text, message.get("message_id"))
        except FreeAgentAPIError as exc:
            self.telegram.send_message(chat_id, f"⚠️ Free-Ares API: {esc(exc)}")

    def _handle_chat(self, chat_id: int, text: str, user_message_id: int | None) -> None:
        data = self.api.chat(text)
        reply = str(data.get("reply") or "").strip() or (
            "Не удалось получить ответ от бесплатной модели. Попробуйте ещё раз."
        )
        model = data.get("model")
        model_line = (
            f"Модель: <code>{esc(model)}</code>"
            if model
            else "Модель: неизвестна (провайдер не сообщил идентификатор)"
        )
        self.telegram.send_message(
            chat_id,
            f"{esc(reply)[:3600]}\n\n<i>{model_line}</i>",
            reply_to_message_id=user_message_id,
        )

    def _authorized(self, user_id: Any) -> bool:
        try:
            return int(user_id) in self.config.allowed_ids
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _chat_id(update: dict[str, Any]) -> int | None:
        message = update.get("message") or (update.get("callback_query") or {}).get("message") or {}
        return (message.get("chat") or {}).get("id")

    # -- commands ---------------------------------------------------------

    def _handle_command(self, chat_id: int, text: str, message: dict[str, Any]) -> None:
        head, _, rest = text.partition(" ")
        command = head.split("@", 1)[0].lower()
        args = rest.strip()
        handlers = {
            "/start": lambda: self.telegram.send_message(chat_id, HELP_TEXT),
            "/help": lambda: self.telegram.send_message(chat_id, HELP_TEXT),
            "/new": lambda: self._new_project(chat_id, args),
            "/plan": lambda: self._plan(chat_id, args),
            "/projects": lambda: self._list_projects(chat_id),
            "/use": lambda: self._use_project(chat_id, args),
            "/status": lambda: self._status(chat_id),
            "/files": lambda: self._files(chat_id, args),
            "/download": lambda: self._download(chat_id, args),
            "/models": lambda: self._models(chat_id),
            "/model": lambda: self._set_model(chat_id, args),
            "/github": lambda: self._github(chat_id, args),
            "/computer": lambda: self._computer(chat_id, args),
            "/cloud": lambda: self._cloud_command(chat_id, args),
            "/run": lambda: self._local_command(chat_id, args),
            "/terminal": lambda: self._local_command(chat_id, args),
            "/cancel": lambda: self._cancel(chat_id),
            "/resume": lambda: self._resume(chat_id, args),
        }
        handler = handlers.get(command)
        if handler is None:
            self.telegram.send_message(chat_id, "Неизвестная команда.\n\n" + HELP_TEXT)
            return
        handler()

    def _new_project(self, chat_id: int, name: str) -> None:
        name = (name or "").strip() or NEW_PROJECT_NAME
        if not PROJECT_NAME_RE.match(name):
            self.telegram.send_message(
                chat_id,
                "⚠️ Недопустимое название проекта.\n"
                "Нужно 1–80 символов: буквы, цифры, пробел, точка, дефис, подчёркивание; "
                "первый символ — буква или цифра.\n"
                "Пример: <code>/new MyProject</code>",
            )
            return
        try:
            project = self.api.create_project(name, goal="")
        except FreeAgentAPIError as exc:
            self.telegram.send_message(chat_id, f"⚠️ Не удалось создать проект: {esc(exc)}")
            return
        self.state.update(chat_id, project_id=project.get("id"), run_id=None)
        self.telegram.send_message(
            chat_id,
            f"🆕 Проект создан: <b>{esc(project.get('name'))}</b>\n"
            f"ID: <code>{esc(project.get('id'))}</code>\n\n"
            "Отправьте задачу текстом.",
        )

    def _default_project_name(self) -> str:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H-%M-%S")
        base = re.sub(r"[^A-Za-z0-9 _.\-]", "-", self.config.default_project_name or "").strip()
        base = base.lstrip(" _.-") or "project"
        return f"{base} {stamp}"[:80]

    def _no_project_hint(self) -> str:
        return (
            "Проект не выбран.\n\n"
            "Создайте новый: <code>/new MyProject</code>\n"
            "или выберите существующий: <code>/projects</code>.\n\n"
            "После этого отправьте задачу текстом."
        )

    def _plan(self, chat_id: int, goal: str) -> None:
        if not goal:
            self.telegram.send_message(chat_id, "Опишите задачу: <code>/plan создать сайт магазина</code>")
            return
        plan = self.api.plan(goal)
        if not plan:
            self.telegram.send_message(chat_id, "План пуст.")
            return
        lines = ["🗺 <b>План</b> (без запросов к моделям)"]
        for index, item in enumerate(plan, 1):
            lines.append(
                f"{index}. <b>{esc(item.get('title'))}</b> · <code>{esc(item.get('role'))}</code>"
            )
            if item.get("acceptance"):
                lines.append("   " + esc(", ".join(item["acceptance"])))
        lines.append("\nЗапустить: отправьте задачу текстом.")
        self.telegram.send_message(chat_id, "\n".join(lines)[:3900])

    def _projects(self) -> list[dict[str, Any]]:
        try:
            return self.api.list_projects()
        except FreeAgentAPIError:
            return []

    def _list_projects(self, chat_id: int) -> None:
        projects = self._projects()
        if not projects:
            self.telegram.send_message(chat_id, "Проектов пока нет. Создайте: <code>/new Мой проект</code>")
            return
        current = self.state.chat(chat_id).get("project_id")
        rows: list[list[dict[str, Any]]] = []
        lines = ["<b>Проекты</b>"]
        for index, project in enumerate(projects[:20], 1):
            mark = "▶️ " if project.get("id") == current else ""
            running = " · выполняется" if project.get("running") else ""
            latest = project.get("latest_run") or {}
            status = latest.get("status") or project.get("status") or "new"
            lines.append(
                f"{mark}{index}. <b>{esc(project.get('name'))}</b> — {esc(status)}{running}\n"
                f"   <code>{esc(project.get('id'))}</code>"
            )
            rows.append(
                [
                    {
                        "text": f"{index}. {str(project.get('name'))[:28]}",
                        "callback_data": f"proj:{project.get('id')}",
                    }
                ]
            )
        self.telegram.send_message(
            chat_id,
            "\n".join(lines) + "\n\nВыберите проект кнопкой или <code>/use N</code>.",
            reply_markup={"inline_keyboard": rows[:10]},
        )

    def _use_project(self, chat_id: int, arg: str) -> None:
        projects = self._projects()
        if not arg:
            self.telegram.send_message(chat_id, "Укажите номер или ID: <code>/use 1</code>")
            return
        chosen: dict[str, Any] | None = None
        if arg.isdigit() and 1 <= int(arg) <= len(projects):
            chosen = projects[int(arg) - 1]
        else:
            chosen = next((p for p in projects if p.get("id") == arg), None)
        if chosen is None:
            self.telegram.send_message(chat_id, "Проект не найден.")
            return
        self.state.update(chat_id, project_id=chosen.get("id"), run_id=None)
        self.telegram.send_message(chat_id, f"▶️ Выбран проект <b>{esc(chosen.get('name'))}</b>.")

    def _current_project(
        self, chat_id: int, *, create: bool = False, default_name: str | None = None
    ) -> dict[str, Any] | None:
        project_id = self.state.chat(chat_id).get("project_id")
        if project_id:
            try:
                return self.api.get_project(project_id)
            except FreeAgentAPIError as exc:
                if exc.status != 404:
                    raise
                self.state.update(chat_id, project_id=None, run_id=None)
        if not create:
            return None
        project = self.api.create_project(default_name or self._default_project_name(), goal="")
        self.state.update(chat_id, project_id=project.get("id"), run_id=None)
        return project

    def _cloud_project(self, chat_id: int) -> dict[str, Any] | None:
        return self._current_project(chat_id, create=True, default_name=CLOUD_PROJECT_NAME)

    # -- tasks ------------------------------------------------------------

    def _start_task(self, chat_id: int, goal: str, user_message_id: int | None) -> None:
        project = self._current_project(chat_id)
        if project is None:
            self.telegram.send_message(chat_id, self._no_project_hint())
            return
        chat = self.state.chat(chat_id)
        run_id = chat.get("run_id")
        if run_id:
            try:
                run = self.api.get_run(run_id)
                if run.get("status") in ACTIVE:
                    self.telegram.send_message(
                        chat_id,
                        f"⏳ В проекте уже выполняется задача <code>{esc(run_id)}</code>.\n"
                        "Дождитесь окончания или отправьте /cancel.",
                    )
                    return
            except FreeAgentAPIError:
                pass
        try:
            started = self.api.start_run(project.get("id"), goal)
        except FreeAgentAPIError as exc:
            self.telegram.send_message(chat_id, f"⚠️ Не удалось запустить задачу: {esc(exc)}")
            return
        run_id = str(started.get("run_id") or "")
        message = self.telegram.send_message(
            chat_id,
            f"🚀 <b>Задача принята</b>\n"
            f"Проект: {esc(project.get('name'))}\n"
            f"Модель: выбирается из бесплатных\n"
            f"Run: <code>{esc(run_id)}</code>\n\n"
            f"{esc(goal[:800])}",
            reply_to_message_id=user_message_id,
            reply_markup={
                "inline_keyboard": [[{"text": "⛔ Отменить", "callback_data": f"cancel:{run_id}"}]]
            },
        )
        self.state.update(
            chat_id,
            project_id=project.get("id"),
            run_id=run_id,
            goal=goal,
            last_seq=0,
            progress_message_id=message.get("message_id"),
            progress_text="",
        )
        self._spawn_watcher(chat_id, project.get("id"), run_id, message.get("message_id"))

    def _spawn_watcher(self, chat_id: int, project_id: str, run_id: str, message_id: int | None) -> None:
        with self._lock:
            if run_id in self._watching:
                return
            self._watching.add(run_id)
        thread = threading.Thread(
            target=self._watch_run,
            args=(chat_id, project_id, run_id, message_id),
            name=f"telegram-run-{run_id}",
            daemon=True,
        )
        thread.start()

    def _watch_run(self, chat_id: int, project_id: str, run_id: str, message_id: int | None) -> None:
        started = self._clock()
        last_seq = int(self.state.chat(chat_id).get("last_seq") or 0)
        last_text = ""
        lines: list[str] = []
        models: set[str] = set()
        previews: dict[str, str] = {}
        status = "queued"
        failures = 0
        try:
            while self._clock() - started < self.config.max_run_minutes * 60:
                try:
                    run = self.api.get_run(run_id)
                    events = self.api.run_log(run_id, after=last_seq)
                    failures = 0
                except FreeAgentAPIError as exc:
                    failures += 1
                    if failures >= 5:
                        self.telegram.send_message(chat_id, f"⚠️ Потеряна связь с API: {esc(exc)}")
                        return
                    time.sleep(min(10.0, self.config.progress_interval * failures))
                    continue
                status = str(run.get("status") or status)
                for event in events:
                    last_seq = max(last_seq, int(event.get("seq") or 0))
                    try:
                        line = self._event_line(event, models, previews)
                    except Exception:
                        line = ""
                    if line:
                        lines.append(line)
                        lines = lines[-14:]
                text = self._progress_text(run, lines, models)
                if text != last_text:
                    self._edit(chat_id, message_id, text)
                    last_text = text
                    self.state.update(chat_id, last_seq=last_seq, progress_text=text)
                if status in TERMINAL:
                    break
                time.sleep(max(0.5, self.config.progress_interval))
            else:
                status = "timeout"

            try:
                run = self.api.get_run(run_id)
            except FreeAgentAPIError:
                run = {}
            try:
                cloud = self.api.cloud_status(project_id)
                for port, url in (cloud.get("previews") or {}).items():
                    previews.setdefault(str(port), str(url))
            except FreeAgentAPIError:
                pass
            final = self._final_text(run, status, models, previews)
            if not self._edit(chat_id, message_id, final):
                for chunk in split_text(final):
                    self.telegram.send_message(chat_id, chunk)
            for url in list(previews.values())[:5]:
                self.telegram.send_message(chat_id, f"🌐 <b>Preview</b>: {esc(url)}", disable_web_page_preview=False)
            self.state.update(chat_id, run_id=None, last_status=status, last_seq=last_seq)
        finally:
            with self._lock:
                self._watching.discard(run_id)

    def _event_line(self, event: dict[str, Any], models: set[str], previews: dict[str, str]) -> str:
        kind = event.get("kind")
        if kind == "plan":
            tasks = event.get("tasks") or []
            return f"🗺 План: {len(tasks)} задач"
        if kind == "task_started":
            model = str(event.get("model") or "")
            if model:
                models.add(model)
            return f"▶️ {esc(event.get('agent'))}: {esc(event.get('title'))}" + (
                f" · <code>{esc(model)}</code>" if model else ""
            )
        if kind == "task_finished":
            model = str(event.get("model") or "")
            if model:
                models.add(model)
            mark = "✅" if event.get("ok") else "❌"
            return f"{mark} {esc(event.get('agent'))}: {esc(str(event.get('summary') or '')[:120])}"
        if kind == "alert":
            return f"⚠️ {esc(event.get('action'))}: {esc(str(event.get('reason') or '')[:160])}"
        if kind == "cloud_exec":
            return f"☁️ <code>{esc(str(event.get('command') or '')[:140])}</code>"
        if kind == "cloud_exec_done" and event.get("exit_code") not in (0, None):
            return f"☁️ команда завершилась с кодом {esc(event.get('exit_code'))}"
        if kind == "cloud_sync":
            return f"☁️ синхронизировано файлов: {esc(event.get('files'))}"
        if kind == "cloud_port":
            url = str(event.get("url") or "")
            if url:
                previews[str(event.get("port"))] = url
            return f"🌐 порт {esc(event.get('port'))} опубликован"
        if kind == "cloud_resume":
            return "☁️ компьютер просыпается"
        if kind == "cloud_ready":
            return "☁️ компьютер готов"
        if kind == "run_finished":
            return (
                f"🏁 запросов: {esc(event.get('requests'))}, "
                f"время: {esc(event.get('duration_s'))}с"
            )
        if kind == "run_status":
            return f"статус: {esc(event.get('status'))}"
        return ""

    def _progress_text(self, run: dict[str, Any], lines: list[str], models: set[str]) -> str:
        status = str(run.get("status") or "queued")
        head = "⏳ <b>Задача выполняется</b>" if status in ACTIVE else "🏁 <b>Задача завершена</b>"
        body = [
            head,
            f"Статус: <code>{esc(status)}</code>",
            f"Модели: {esc(', '.join(sorted(models)) or 'выбирается')}",
        ]
        if lines:
            body.append("")
            body.extend(lines[-10:])
        return "\n".join(body)[:3900]

    def _final_text(
        self,
        run: dict[str, Any],
        status: str,
        models: set[str],
        previews: dict[str, str],
    ) -> str:
        report = run.get("report") or {}
        results = report.get("results") or []
        if report:
            for result in results:
                if result.get("model"):
                    models.add(str(result["model"]))
        mark = "✅" if status == "done" else ("⛔" if status == "stopped" else "⚠️")
        lines = [
            f"{mark} <b>Готово</b>: <code>{esc(status)}</code>",
            f"Проект: <code>{esc(run.get('project_id'))}</code>",
            f"Модели: {esc(', '.join(sorted(models)) or 'n/a')}",
        ]
        if report:
            lines.append(
                f"Запросов: {esc(report.get('requests'))} · "
                f"время: {esc(report.get('duration_s'))}с · "
                f"стоимость: ${esc(report.get('cost_usd'))}"
            )
        if run.get("error"):
            lines.append(f"Ошибка: {esc(str(run['error'])[:700])}")
        if results:
            lines.append("")
            for result in results[:10]:
                item_mark = "✅" if result.get("ok") else "❌"
                lines.append(
                    f"{item_mark} {esc(result.get('agent'))}: "
                    f"{esc(str(result.get('summary') or result.get('error') or '')[:180])}"
                )
        files: list[str] = []
        for result in results:
            for path in result.get("files") or []:
                if path and path not in files:
                    files.append(path)
        if files:
            lines.append("")
            lines.append("Файлы: " + esc(", ".join(files[:20])))
        if previews:
            lines.append("")
            lines.append("🌐 <b>Preview</b>:")
            for port, url in list(previews.items())[:5]:
                lines.append(f"• порт {esc(port)}: {esc(url)}")
        elif status == "done":
            lines.append("")
            lines.append("Превью не запущено. Проверьте /computer или отправьте /files.")
        return "\n".join(lines)[:3900]

    def _edit(self, chat_id: int, message_id: int | None, text: str) -> bool:
        if not message_id:
            return False
        try:
            self.telegram.edit_message_text(chat_id, message_id, text)
            return True
        except TelegramError:
            return False

    # -- status, files, models, computer ----------------------------------

    def _status(self, chat_id: int) -> None:
        project = self._current_project(chat_id)
        if project is None:
            self.telegram.send_message(chat_id, "Текущего проекта нет. Создайте: <code>/new</code>")
            return
        chat = self.state.chat(chat_id)
        run_id = chat.get("run_id")
        run: dict[str, Any] = {}
        if run_id:
            try:
                run = self.api.get_run(run_id)
            except FreeAgentAPIError:
                run = {}
        if not run:
            runs = self.api.list_runs(project.get("id"), limit=1)
            run = runs[0] if runs else {}
        lines = [
            f"<b>{esc(project.get('name'))}</b>",
            f"ID: <code>{esc(project.get('id'))}</code>",
            f"Статус: <code>{esc(run.get('status') or project.get('status') or 'new')}</code>",
        ]
        if run.get("goal"):
            lines.append(f"Задача: {esc(str(run['goal'])[:400])}")
        if run.get("id"):
            lines.append(f"Run: <code>{esc(run['id'])}</code>")
        if run.get("requests") is not None:
            lines.append(f"Запросов: {esc(run.get('requests'))}")
        if run.get("error"):
            lines.append(f"Ошибка: {esc(str(run['error'])[:500])}")
        report = run.get("report") or {}
        models = sorted({str(r.get("model")) for r in report.get("results") or [] if r.get("model")})
        if models:
            lines.append("Модели: " + esc(", ".join(models)))
        try:
            settings = self.api.settings()
            lines.append(f"GitHub: <code>{esc(settings.get('github_mode'))}</code>")
        except FreeAgentAPIError:
            pass
        try:
            cloud = self.api.cloud_status(project.get("id"))
            if cloud.get("enabled"):
                state = cloud.get("state") or "не создан"
                budget = cloud.get("budget") or {}
                provider = str(cloud.get("provider") or "cloud").upper()
                lines.append(
                    f"☁️ {esc(provider)}: {esc(state)} · осталось {esc(budget.get('remaining_hours'))} ч"
                )
                for port, url in (cloud.get("previews") or {}).items():
                    lines.append(f"🌐 {esc(url)}")
        except FreeAgentAPIError:
            pass
        self.telegram.send_message(chat_id, "\n".join(lines))

    def _flatten_tree(self, tree: list[dict[str, Any]], prefix: str = "") -> list[str]:
        out: list[str] = []
        for item in tree:
            path = f"{prefix}{item.get('name', '')}"
            if item.get("type") == "dir":
                out.append(path + "/")
                out.extend(self._flatten_tree(item.get("children") or [], path + "/"))
            else:
                out.append(path)
            if len(out) >= 200:
                break
        return out

    def _files(self, chat_id: int, path: str) -> None:
        project = self._current_project(chat_id)
        if project is None:
            self.telegram.send_message(chat_id, "Текущего проекта нет. Создайте: <code>/new</code>")
            return
        if path:
            self._send_file(chat_id, project.get("id"), path)
            return
        tree = self.api.tree(project.get("id"), depth=4)
        paths = self._flatten_tree(tree.get("tree") or [])
        if not paths:
            self.telegram.send_message(chat_id, "Проект пока пуст.")
            return
        body = "\n".join(f"<code>{esc(item)}</code>" for item in paths[:80])
        more = f"\n… ещё {len(paths) - 80}" if len(paths) > 80 else ""
        self.telegram.send_message(
            chat_id,
            f"<b>Файлы {esc(project.get('name'))}</b>\n{body}{more}\n\n"
            "Открыть: <code>/files путь/файл</code> · скачать: <code>/download путь/файл</code>",
        )

    def _send_file(self, chat_id: int, project_id: str, path: str) -> None:
        try:
            data = self.api.read_file(project_id, path)
        except FreeAgentAPIError as exc:
            self.telegram.send_message(chat_id, f"⚠️ {esc(exc)}")
            return
        if data.get("binary"):
            self._download(chat_id, path)
            return
        content = str(data.get("content") or "")
        if len(content) > 3500:
            self._download(chat_id, path)
            return
        self.telegram.send_message(chat_id, f"<code>{esc(path)}</code>\n<pre>{esc(content)}</pre>")

    def _download(self, chat_id: int, path: str) -> None:
        if not path:
            self.telegram.send_message(chat_id, "Укажите путь: <code>/download index.html</code>")
            return
        project = self._current_project(chat_id)
        if project is None:
            self.telegram.send_message(chat_id, "Текущего проекта нет.")
            return
        try:
            data = self.api.download(project.get("id"), path)
        except FreeAgentAPIError as exc:
            self.telegram.send_message(chat_id, f"⚠️ {esc(exc)}")
            return
        filename = os.path.basename(path) or "file"
        self.telegram.send_document(chat_id, filename, data, caption=f"{project.get('name')}: {path}")

    def _models(self, chat_id: int) -> None:
        data = self.api.models()
        models = data.get("models") or []
        lines = [
            "<b>Бесплатные модели</b>",
            f"Политика: <code>{esc(data.get('policy'))}</code>",
            f"Закреплена: <code>{esc(data.get('pinned') or 'auto')}</code>",
            f"По умолчанию: <code>{esc(data.get('default'))}</code>",
            "",
        ]
        for model in models[:20]:
            tools = "tools" if model.get("tools") else "no-tools"
            lines.append(f"• <code>{esc(model.get('id'))}</code> ({tools})")
        if len(models) > 20:
            lines.append(f"… ещё {len(models) - 20}")
        lines.append("")
        lines.append("Выбрать: <code>/model vendor/model:free</code> · авто: <code>/model auto</code>")
        self.telegram.send_message(chat_id, "\n".join(lines)[:3900])

    def _set_model(self, chat_id: int, arg: str) -> None:
        if not arg:
            self.telegram.send_message(chat_id, "Укажите модель или <code>auto</code>.")
            return
        model = None if arg.lower() in {"auto", "none", "default"} else arg
        try:
            self.api.pin_model(model)
        except FreeAgentAPIError as exc:
            self.telegram.send_message(chat_id, f"⚠️ {esc(exc)}")
            return
        self.telegram.send_message(
            chat_id, f"✅ Модель: <code>{esc(model or 'auto (free)')}</code>"
        )

    def _github(self, chat_id: int, arg: str) -> None:
        mode = arg.strip().lower()
        if mode not in {"read", "write", "push"}:
            settings = self.api.settings()
            self.telegram.send_message(
                chat_id,
                f"GitHub режим: <code>{esc(settings.get('github_mode'))}</code>\n"
                "read — только чтение; write — файлы, ветки, коммиты; "
                "push — отправка в GitHub.\n"
                "Изменить: <code>/github write</code>",
            )
            return
        self.api.set_github_mode(mode)
        self.telegram.send_message(chat_id, f"✅ GitHub режим: <code>{esc(mode)}</code>")

    def _computer(self, chat_id: int, arg: str) -> None:
        project = self._cloud_project(chat_id)
        if project is None:
            self.telegram.send_message(chat_id, "Не удалось создать проект для облачного компьютера.")
            return
        action = arg.strip().lower()
        try:
            if action in {"", "ensure", "start", "on"}:
                self.telegram.send_message(chat_id, "☁️ Создаю/бужу компьютер…")
                self.api.cloud_ensure(project.get("id"))
            elif action in {"pause", "stop", "off"}:
                result = self.api.cloud_pause(project.get("id"))
                self.telegram.send_message(chat_id, f"☁️ Пауза: {esc(result.get('state'))}")
            status = self.api.cloud_status(project.get("id"), refresh_usage=True)
        except FreeAgentAPIError as exc:
            self.telegram.send_message(chat_id, f"⚠️ {esc(exc)}")
            return
        if not status.get("enabled"):
            self.telegram.send_message(
                chat_id,
                "☁️ Облачный компьютер не настроен. Добавьте <code>TASKCLOUD_API_KEY</code> "
                "или <code>E2B_API_KEY</code> на сервере и выберите провайдера через "
                "<code>FREEAGENT_CLOUD_BACKEND</code>.",
            )
            return
        budget = status.get("budget") or {}
        lines = [
            f"☁️ <b>Cloud computer: {esc(str(status.get('provider') or 'cloud').upper())}</b>",
            f"Состояние: <code>{esc(status.get('state') or 'не создан')}</code>",
            f"Sandbox: <code>{esc(status.get('sandbox_id') or '—')}</code>",
            f"Размер: {esc(status.get('size'))} · каталог: <code>{esc(status.get('app_dir'))}</code>",
            f"Свободных часов: <b>{esc(budget.get('remaining_hours'))}</b> "
            f"(резерв {esc(budget.get('reserve_hours'))})",
            f"Сессия: {esc(round(float(budget.get('session_seconds') or 0) / 60, 1))} мин",
        ]
        if status.get("error"):
            lines.append(f"Ошибка: {esc(status['error'])}")
        previews = status.get("previews") or {}
        if previews:
            lines.append("")
            for port, url in previews.items():
                lines.append(f"🌐 порт {esc(port)}: {esc(url)}")
        else:
            lines.append("\nПревью появится после <code>cloud_start_server</code>.")
        self.telegram.send_message(
            chat_id,
            "\n".join(lines),
            reply_markup={
                "inline_keyboard": [
                    [
                        {"text": "▶️ Запустить", "callback_data": "cloud:ensure"},
                        {"text": "⏸ Пауза", "callback_data": "cloud:pause"},
                    ]
                ]
            },
        )

    def _local_command(self, chat_id: int, command: str) -> None:
        if not command:
            self.telegram.send_message(chat_id, "Укажите команду: <code>/run ls -la</code>")
            return
        project = self._current_project(chat_id, create=True)
        result = self.api.terminal(project.get("id"), command)
        if result.get("blocked"):
            self.telegram.send_message(chat_id, f"⛔ {esc(result['blocked'])}")
            return
        output = (result.get("stdout") or "") + (
            ("\n" + result["stderr"]) if result.get("stderr") else ""
        )
        header = f"<code>$ {esc(command)}</code>\nexit={esc(result.get('exit_code'))}"
        self.telegram.send_message(chat_id, f"{header}\n<pre>{esc(output[:3500])}</pre>")

    def _cloud_command(self, chat_id: int, command: str) -> None:
        if not command:
            self.telegram.send_message(
                chat_id, "Укажите команду: <code>/cloud python3 --version</code>"
            )
            return
        project = self._current_project(chat_id, create=True)
        self.telegram.send_message(chat_id, f"☁️ <code>{esc(command[:500])}</code>")
        result = self.api.cloud_exec(project.get("id"), command)
        output = (result.get("stdout") or "") + (
            ("\n" + result["stderr"]) if result.get("stderr") else ""
        )
        header = f"exit={esc(result.get('exit_code'))} · {esc(result.get('duration_ms'))} ms"
        self.telegram.send_message(chat_id, f"{header}\n<pre>{esc(output[:3500])}</pre>")

    def _cancel(self, chat_id: int) -> None:
        run_id = self.state.chat(chat_id).get("run_id")
        if not run_id:
            self.telegram.send_message(chat_id, "Активной задачи нет.")
            return
        try:
            result = self.api.stop_run(run_id)
        except FreeAgentAPIError as exc:
            self.telegram.send_message(chat_id, f"⚠️ {esc(exc)}")
            return
        self.telegram.send_message(
            chat_id,
            "⛔ Остановка запрошена." if result.get("ok") else "Задача уже не выполняется.",
        )

    def _resume(self, chat_id: int, arg: str) -> None:
        project = self._current_project(chat_id)
        if project is None:
            self.telegram.send_message(chat_id, "Текущего проекта нет.")
            return
        goal = arg.strip() or None
        try:
            started = self.api.resume_run(project.get("id"), goal)
        except FreeAgentAPIError as exc:
            self.telegram.send_message(chat_id, f"⚠️ {esc(exc)}")
            return
        run_id = str(started.get("run_id") or "")
        message = self.telegram.send_message(
            chat_id, f"▶️ Продолжаю задачу.\nRun: <code>{esc(run_id)}</code>"
        )
        self.state.update(
            chat_id,
            project_id=project.get("id"),
            run_id=run_id,
            last_seq=0,
            progress_text="",
            progress_message_id=message.get("message_id"),
        )
        self._spawn_watcher(chat_id, project.get("id"), run_id, message.get("message_id"))

    # -- uploads and callbacks --------------------------------------------

    def _handle_upload(self, chat_id: int, message: dict[str, Any]) -> None:
        document = message.get("document")
        photos = message.get("photo") or []
        if document:
            file_id = document.get("file_id")
            filename = document.get("file_name") or f"upload-{int(self._clock())}.bin"
        elif photos:
            file_id = photos[-1].get("file_id")
            filename = f"photo-{int(self._clock())}.jpg"
        else:
            return
        try:
            project = self._current_project(chat_id, create=True)
            info = self.telegram.get_file(str(file_id))
            data = self.telegram.download_file(str(info.get("file_path") or ""))
            result = self.api.upload(project.get("id"), filename, data)
        except (TelegramError, FreeAgentAPIError) as exc:
            self.telegram.send_message(chat_id, f"⚠️ Не удалось загрузить файл: {esc(exc)}")
            return
        self.telegram.send_message(
            chat_id,
            f"📎 Файл сохранён: <code>{esc(result.get('path'))}</code> ({len(data)} байт)",
        )
        caption = (message.get("caption") or "").strip()
        if caption and not caption.startswith("/"):
            self._start_task(chat_id, caption, message.get("message_id"))

    def handle_callback(self, callback: dict[str, Any]) -> None:
        callback_id = str(callback.get("id") or "")
        user_id = (callback.get("from") or {}).get("id")
        message = callback.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        data = str(callback.get("data") or "")
        if chat_id is None:
            return
        if not self._authorized(user_id):
            self.telegram.answer_callback_query(callback_id, "Доступ запрещён")
            return
        try:
            if data.startswith("proj:"):
                project_id = data[5:]
                project = self.api.get_project(project_id)
                self.state.update(chat_id, project_id=project_id, run_id=None)
                self.telegram.answer_callback_query(callback_id, "Проект выбран")
                self.telegram.send_message(chat_id, f"▶️ <b>{esc(project.get('name'))}</b>")
            elif data == "cloud:ensure":
                project = self._cloud_project(chat_id)
                self.telegram.answer_callback_query(callback_id, "Запускаю…")
                self.api.cloud_ensure(project.get("id"))
                self._computer(chat_id, "status")
            elif data == "cloud:pause":
                project = self._cloud_project(chat_id)
                self.api.cloud_pause(project.get("id"))
                self.telegram.answer_callback_query(callback_id, "Пауза")
                self._computer(chat_id, "status")
            elif data.startswith("cancel:"):
                run_id = data[7:]
                self.api.stop_run(run_id)
                self.telegram.answer_callback_query(callback_id, "Останавливаю")
            elif data.startswith("resume:"):
                self.telegram.answer_callback_query(callback_id, "Продолжаю")
                self.state.update(chat_id, project_id=data[7:], run_id=None)
                self._resume(chat_id, "")
            else:
                self.telegram.answer_callback_query(callback_id)
        except FreeAgentAPIError as exc:
            self.telegram.answer_callback_query(callback_id, "Ошибка")
            self.telegram.send_message(chat_id, f"⚠️ {esc(exc)}")
