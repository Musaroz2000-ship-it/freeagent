# Архитектура Free-Ares

Free-Ares — один Python-пакет `freeagent`. Веб-интерфейс (React) собирается в
`freeagent/server/static` и отдаётся тем же FastAPI-сервером, поэтому всё
запускается одной командой.

## Слои

```
веб (React) / Telegram / CLI
        │
        ├── freeagent/server      FastAPI: авторизация, проекты, запуски, файлы,
        │                          терминал, облако, GitHub, настройки, SSE
        │      jobs.py            RunManager: поток на запуск, семафоры, события,
        │                          остановка/продолжение, восстановление после падения
        │
        ├── freeagent/platform    мозг: Orchestrator → Planner → Executor →
        │      orchestrator.py    Runtime → Verification → Recovery → Memory/State
        │      router.py          выбор модели по роли и задаче
        │      roles.py           10 специалистов с ограниченным набором инструментов
        │
        ├── freeagent/ai          провайдеры и журнал запросов
        │      client.py          ChatClient + адаптеры (OpenAI, OpenRouter, Gemini,
        │                          Groq, Cerebras, Mistral, Ollama)
        │      providers.py       id модели → провайдер, ключ, базовый URL
        │      catalog.py         каталог бесплатных моделей (live + кэш)
        │      selection.py       оценка модели под тип задачи
        │      health.py          счётчики, лимиты, circuit breaker
        │      journal.py         SQLite-журнал каждой попытки
        │
        ├── freeagent/mini        движок без SDK: Workspace, инструменты, git/GitHub
        ├── freeagent/cloud       E2B и TaskCloud: удалённый компьютер, бюджет часов
        ├── freeagent/browser     Chromium + Playwright в песочнице, URLPolicy
        ├── freeagent/documents   чтение PDF/DOCX/XLSX/CSV/TSV/TXT без доверия
        ├── freeagent/safefs.py   SafeRoot: запрет выхода за проект
        ├── freeagent/isolation.py bubblewrap-песочница для локального терминала
        └── freeagent/telegram    бот поверх REST API
```

## Как выполняется задача

1. **Понимание.** `TemplatePlanner` разбирает цель по ключевым словам и
   строит DAG задач: `research` → `backend`/`frontend`/`mobile`/`game`/`design`
   → `qa`, при необходимости `security` и `devops`.
2. **Выбор модели.** `ModelRouter` оценивает бесплатные модели под тип задачи
   (код, планирование, анализ, проверка), учитывает здоровье провайдера,
   прошлые ошибки и веса из настроек. При включённой основной модели ChatGPT
   она выбирается первой.
3. **Выполнение.** `AgentRuntime` даёт агенту системный промпт роли, описание
   задачи, критерии приёмки и инструменты. Цикл: запрос → вызовы инструментов →
   результат → следующий запрос. Повтор одного и того же вызова получает
   замечание, после двух замечаний задача останавливается.
4. **Проверка.** `VerificationEngine` выполняет реальные проверки: файл
   существует и не пуст, команда завершилась с кодом 0, найдено нужное число
   файлов. Критерии берутся из `acceptance` задачи. Провал возвращается агенту
   как обратная связь и повторяется в пределах `max_attempts`.
5. **Восстановление.** `RecoveryPolicy` решает: повторить, сменить модель,
   повысить роль до `lead` или остановиться. Смена модели не сбрасывает
   сообщения и план.
6. **Сохранение.** После каждого этапа пишутся состояние, память, транскрипты и
   события; отчёт содержит задачи, результаты, число запросов и стоимость.

## Что где хранится

```
<data>/                       данные сервера (--data-dir)
  freeagent.db                SQLite: пользователи, проекты, запуски, события, настройки
  quota.json                  дневной счётчик запросов
  ai/journal.db               журнал попыток модели
  ai/health.json              здоровье провайдеров и circuit breaker
  cloud/budget.json           израсходованные бесплатные часы E2B
  backups/                    резервные копии
  projects/<id>/              рабочие каталоги проектов
<project>/.freeagent/         внутренние данные проекта
  platform/state.json         план, статусы, результаты (для «Продолжай»)
  platform/memory.jsonl       журнал решений и результатов
  platform/transcripts/*.jsonl полный диалог каждого агента
  ai/journal.db               журнал запросов CLI-запусков
  cloud.json                  выбранный sandbox проекта
```

## Инварианты

- Ни одна платная модель не запускается без явного `FREEAGENT_ALLOW_PAID_PRIMARY=1`
  и только из закрытого списка `PRIMARY_MODELS`.
- Каждый путь проходит через `safe_join`/`SafeRoot`: выход за проект, `..`,
  абсолютные пути и симлинки запрещены.
- Локальный терминал не использует shell и работает только в песочнице
  (bubblewrap). Если песочница недоступна, терминал честно выключается, а
  выполнение идёт через облачный компьютер.
- Секреты не попадают в ответы API, логи и Git; тесты это проверяют.
- Задача считается выполненной только после проверки, а не после генерации кода.
- Запуски ограничены `Limits` (запросы, время, параллельность, шаги).

## Интерфейсы

- `GET /api/health` — состояние сервера без авторизации.
- `POST /api/auth/login` — сессия по паролю администратора.
- `GET/POST /api/projects` — проекты; `/api/projects/{id}/tree|file|download` — файлы.
- `POST /api/projects/{id}/runs` — запуск; `/resume`, `/retry`, `/stop`.
- `GET /api/runs/{id}/events` — SSE-поток, `/log` — записанная история.
- `GET /api/models`, `/providers`, `/primary`, `/stats`, `/history`, `/select`.
- `GET /api/cloud`, `/api/projects/{id}/cloud` — удалённый компьютер.
- `GET /api/settings`, `PUT /api/settings` — лимиты, веса, критик, пин модели.

Полный список — в `freeagent/server/app.py` и `api_*.py`.
