# Модели: основная ChatGPT и бесплатный резерв

Free-Ares работает только на бесплатных моделях, пока пользователь явно не
подключит свою основную модель. Основная модель — это официальный API OpenAI
(аккаунт ChatGPT). Она не включается сама, даже если ключ лежит в окружении.

## Порядок выбора

| Приоритет | Источник | Когда используется | Деньги |
| --- | --- | --- | --- |
| 1 | Основная модель (OpenAI, официальный API) | `OPENAI_API_KEY` + `FREEAGENT_ALLOW_PAID_PRIMARY=1` | Платно, по токенам у OpenAI |
| 2 | OpenRouter `:free` / `openrouter/free` | основной модели нет, ошибка, квота, таймаут | Бесплатно |
| 3 | Google Gemini, Groq, Cerebras, Mistral | если есть бесплатный ключ | Бесплатный тариф |
| 4 | Ollama | локальный демон запущен | Бесплатно (своё железо) |

Переключение делает `ModelRouter` (`freeagent/platform/router.py`): основная
модель выбирается первой, при ошибке `next_alternative` берёт бесплатную модель
другого провайдера и никогда не повторяет уже упавшую. Пин пользователя
(`model_pin` в настройках или `--model`) важнее основной модели.

## Можно ли подключить ChatGPT по подписке

Нет. Подписка ChatGPT Plus/Pro даёт доступ к сайту и приложениям, но **не**
даёт права вызывать модели через API. Официальные способы:

1. **OpenAI API key** — https://platform.openai.com/api-keys. Оплата по токенам,
   требуется платёжный аккаунт OpenAI. Это единственный официальный способ
   обращаться к моделям ChatGPT из стороннего приложения.
2. **Azure OpenAI** — официальный, но тоже платный и требует договора; в
   Free-Ares не подключён.

Бесплатного официального API для подписки ChatGPT не существует. Поэтому
Free-Ares не притворяется, что он есть.

Запрещено и не реализовано: извлечение внутренних запросов сайта ChatGPT,
перехват cookies и токенов, использование чужой сессии, обход лимитов,
неофициальные endpoints. Такие способы ломают условия использования и
безопасность аккаунта.

## Как включить основную модель

```bash
export OPENAI_API_KEY=sk-...                 # официальный ключ
export FREEAGENT_ALLOW_PAID_PRIMARY=1        # явное согласие на платные вызовы
export FREEAGENT_PRIMARY_MODEL=openai/gpt-4o-mini   # необязательно
freeagent models                             # проверить, что модель видна
freeagent doctor                             # проверить провайдеров
```

Допустимые id: `openai/gpt-4o-mini`, `openai/gpt-4.1-mini`, `openai/gpt-4o`
(`PRIMARY_MODELS` в `freeagent/models.py`). Любой другой id, включая
`openai/o1` или `gpt-4`, отклоняется: список закрыт.

Без `FREEAGENT_ALLOW_PAID_PRIMARY=1` ключ игнорируется полностью: ни один
запрос не уходит в OpenAI, а `assert_free_model` продолжает отклонять платные
модели.

## Что видно пользователю

- `GET /api/models/primary` — включена ли основная модель, какая, есть ли ключ,
  почему недоступна, что нужно сделать.
- `GET /api/models/providers` — состояние провайдеров, `paid: true` у OpenAI,
  политика `free-only` или `primary-then-free`.
- `GET /api/models/select?role=dev` — какая модель будет выбрана и почему.
- `GET /api/models/stats` и `/api/models/history` — запросы, ошибки,
  переключения, стоимость из журнала `AIJournal`.
- В веб-интерфейсе: «AI Router → Providers → Primary model (ChatGPT)».

Стоимость показывается только та, что вернул провайдер. Если провайдер не
сообщает цену, в журнале `cost_usd = 0`, а не выдуманное число; для бесплатных
моделей это норма.

## Переключение и сохранение контекста

`AgentRuntime` ловит ошибки провайдера, классифицирует их
(`freeagent/ai/client.py`) и просит `Orchestrator.failover_model` выбрать
следующую модель. Уже выполненные шаги, план, файлы и состояние задачи лежат в
`<project>/.freeagent/platform/` и в транскриптах, поэтому смена модели не
начинает работу заново: новая модель получает тот же диалог и тот же план.

Причины переключения: `quota_exhausted`, `rate_limited`, `auth`, `timeout`,
`network`, `server_error`, `model_unavailable`. Повторы ограничены
(`max_attempts`, `max_requests`), бесконечного цикла нет.

## Бесплатные провайдеры

| Провайдер | Переменная | Бесплатный тариф | Карта |
| --- | --- | --- | --- |
| OpenRouter | `OPENROUTER_API_KEY` | модели с `:free`, 50 запросов/день на аккаунт | не нужна |
| Google Gemini | `GEMINI_API_KEY` | AI Studio free tier, лимиты в минуту/день | не нужна |
| Groq | `GROQ_API_KEY` | бесплатный tier, лимиты по токенам в минуту | не нужна |
| Cerebras | `CEREBRAS_API_KEY` | бесплатный tier | не нужна |
| Mistral | `MISTRAL_API_KEY` | Experiment tier | не нужна |
| Ollama | — | локально, без сети | не нужна |

Лимиты меняются у провайдеров; Free-Ares хранит только то, что реально знает
(журнал, счётчики, `429`), и показывает «неизвестно», если провайдер молчит.
`DailyQuota` (`freeagent/platform/quota.py`) останавливает новые запуски при
исчерпании дневного лимита OpenRouter.

## Проверка

```bash
python -m pytest tests/test_primary_model.py tests/test_ai_failover.py \
    tests/test_ai_clients.py tests/test_server_models.py -q
```
