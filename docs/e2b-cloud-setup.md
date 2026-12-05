# E2B как альтернативный облачный компьютер

Free-Ares уже умеет давать агентам облачный Linux-компьютер. Раньше это был
только TaskCloud. Теперь тот же `CloudComputer` и те же инструменты `cloud_*`
могут работать через официальный SDK **E2B**. Основная архитектура не менялась:
Telegram-бот, REST API, mini-engine и multi-agent engine по-прежнему вызывают
один и тот же интерфейс.

## 1. Что добавлено

- `freeagent/cloud/backends/taskcloud.py` — адаптер существующего TaskCloud
  клиента (поведение по умолчанию сохранено).
- `freeagent/cloud/backends/e2b.py` — адаптер официального `e2b` SDK.
- `freeagent/cloud/errors.py` — общие ошибки `CloudError` / `CloudBudgetError`.
- `FREEAGENT_CLOUD_BACKEND=auto|taskcloud|e2b` — выбор провайдера.
- Отдельный локальный бюджет: `budget.json` для TaskCloud и
  `budget-e2b.json` для E2B. Переключение провайдера не смешивает счётчики.
- Состояние sandbox в `.freeagent/cloud.json` теперь хранит `provider`.
  При переключении старый sandbox-id не используется: создаётся новый.

TaskCloud остаётся провайдером по умолчанию. Если в окружении есть только
`E2B_API_KEY`, режим `auto` сам выберет E2B. Если есть оба ключа, `auto`
оставит TaskCloud — это защищает существующие установки от неожиданного
переключения.

## 2. Безопасное хранение `E2B_API_KEY`

Ключ нельзя коммитить, вставлять в чат, логи или скриншоты. Используйте один
из вариантов:

### All Hands

В интерфейсе All Hands откройте **Settings → Secrets** (раздел пользовательских
секретов), нажмите **Add a new secret** и заполните:

1. **Name**: `E2B_API_KEY` (точное имя, без пробелов).
2. **Value**: ключ из E2B Dashboard → API keys.
3. **Description**: например, `E2B cloud sandbox for Free-Ares`.
4. Нажмите **Add secret**.

Секреты попадают в окружение новых разговоров/сессий, поэтому после сохранения
перезапустите `freeagent serve` (или начните новый разговор). Проверка без
печати значения:

```bash
python -c 'import os; print("E2B_API_KEY:", "set" if os.getenv("E2B_API_KEY") else "missing")'
```

Если в вашей установке All Hands вместо Secrets используется раздел
**Environment Variables**, добавьте туда переменную с тем же именем
`E2B_API_KEY`. Не создавайте файл с ключом внутри репозитория.

### Локальный запуск

```bash
cp .env.example .env
chmod 600 .env
# откройте .env в редакторе и заполните E2B_API_KEY
```

`.env` уже в `.gitignore`. Не передавайте его в Docker-образ и не копируйте в
публичные каталоги.

### Render / другой хостинг

Добавьте `E2B_API_KEY` как secret/environment variable в панели хостинга
вручную. В `render.yaml` этого ключа намеренно нет: иначе TaskCloud-only
развёртывание требовало бы ещё один необязательный секрет. Не записывайте
значение в YAML.

### Docker

Передавайте ключ во время запуска, а не в `Dockerfile`:

```bash
docker run --rm -p 8000:8000 --env-file .env free-ares
```

## 3. Установка SDK

В Docker-образе `e2b` уже установлен через `requirements.txt`. Для локальной
установки:

```bash
pip install -e ".[e2b]"
```

Проверка импорта:

```bash
python -c "import e2b; print(e2b.__version__)"
```

## 4. Настройка

Минимальный вариант только с E2B:

```dotenv
FREEAGENT_CLOUD_ENABLED=1
FREEAGENT_CLOUD_BACKEND=e2b
E2B_API_KEY=...
E2B_TEMPLATE=base
E2B_SESSION_SECONDS=3600
E2B_FREE_HOURS=20
```

Переключение обратно на TaskCloud:

```dotenv
FREEAGENT_CLOUD_BACKEND=taskcloud
TASKCLOUD_API_KEY=...
```

Или уберите `FREEAGENT_CLOUD_BACKEND` и оставьте только `TASKCLOUD_API_KEY` —
`auto` выберет TaskCloud.

### Переменные E2B

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `E2B_API_KEY` | — | ключ из E2B Dashboard → API keys |
| `FREEAGENT_CLOUD_BACKEND` | `auto` | `auto`, `taskcloud` или `e2b` |
| `E2B_TEMPLATE` | `base` | имя или ID шаблона E2B |
| `E2B_SESSION_SECONDS` | `3600` | максимум жизни sandbox за запуск; Hobby допускает 1 час |
| `E2B_FREE_HOURS` | `20` | консервативный локальный лимит часов |
| `E2B_CPU_COUNT` | пусто | необязательные CPU; пусто = размер шаблона |
| `E2B_MEMORY_MB` | пусто | необязательная память; пусто = размер шаблона |
| `E2B_BOOTSTRAP` | `0` | ставить git/python/node через apt; нужно только для «пустого» шаблона |

`E2B_FREE_HOURS=20` — это **локальный предохранитель**, а не утверждение о
точном балансе аккаунта. E2B тарифицирует sandbox по секундам, а бесплатный
Hobby-план может иметь кредит или месячный лимит в зависимости от аккаунта.
Поставьте значение не больше реального лимита. Локальный счётчик всё равно
останавливает запуск при исчерпании.

## 5. Как это работает

1. `CloudService` выбирает backend по `FREEAGENT_CLOUD_BACKEND`.
2. `CloudComputer.ensure_running()` создаёт sandbox через `Sandbox.create`.
3. Для E2B включается `lifecycle={"on_timeout": "pause"}`. Sandbox не
   удаляется вместе с файлами, а ставится на паузу; пока он на паузе,
   вычислительные секунды не тарифицируются.
4. Каждая операция продлевает timeout через `set_timeout`, но не больше
   `E2B_SESSION_SECONDS`.
5. `pause()` вызывает `sandbox.pause()`, `ensure_running()` — `Sandbox.connect`,
   который возобновляет sandbox с диском и памятью.
6. `cloud_start_server` запускает команду через `nohup`, пишет лог в
   `/tmp/freeagent/<id>.log` и возвращает публичный `https://...e2b.app` URL.
7. `cloud_logs` без аргумента показывает историю команд, а
   `cloud_logs(command_id=...)` читает лог фонового сервера; вывод доступен и
   после завершения команды запуска.

## 6. Проверка

Сначала read-only preflight. Он не создаёт sandbox, не отправляет сообщения
Telegram и не печатает ключи:

Если ключ лежит в `.env`:

```bash
set -a; . ./.env; set +a
python scripts/preflight_telegram_taskcloud.py
```

Если ключ добавлен в All Hands **Settings → Secrets**, `.env` не нужен:

```bash
python scripts/preflight_telegram_taskcloud.py
```

Ожидаемо: `cloud backend: selected=e2b, enabled=True`, `e2b key: OK`.

Затем API. Эти команды создают **реальный** sandbox, поэтому используйте
только бесплатный Hobby-аккаунт/кредиты и сразу ставьте компьютер на паузу:

```bash
freeagent cloud --backend e2b status
freeagent cloud --backend e2b ensure -p ./projects/e2b-smoke
freeagent cloud --backend e2b status -p ./projects/e2b-smoke
freeagent cloud --backend e2b pause -p ./projects/e2b-smoke
```

Для проверки команды внутри sandbox (и гарантированного `pause` в `finally`):

```bash
python - <<'PY'
import os
from freeagent.cloud import CloudService

assert os.getenv("E2B_API_KEY"), "E2B_API_KEY is not set"
service = CloudService("data")
computer = service.for_project("e2b-smoke", "projects/e2b-smoke")
try:
    sandbox = computer.ensure_running()
    print("sandbox:", sandbox["id"], sandbox["state"])
    result = computer.exec("uname -a")
    print("exit:", result.exit_code)
    print(result.stdout.strip())
finally:
    computer.pause()
PY
```

Для первого smoke-теста можно выставить `E2B_FREE_HOURS=1` и
`E2B_SESSION_SECONDS=600`, чтобы локальный предохранитель сработал раньше.

В Telegram: `/computer`, кнопка «Запустить», затем `/cloud uname -a`.

Тесты без сети:

```bash
pytest -q tests/test_e2b.py
pytest -q
```

## 7. Ограничения и типовые ошибки

- **Hobby-план E2B**: максимум 1 час на sandbox. `E2B_SESSION_SECONDS` больше
  `3600` на Hobby вернёт ошибку API; на Pro можно поднять до `86400`.
- **`E2B is selected but E2B_API_KEY is empty`** — ключ не добавлен в окружение
  процесса, который запускает сервер.
- **`E2B SDK is not installed`** — выполните `pip install -e ".[e2b]"` или
  пересоберите Docker-образ.
- **401 / unauthorized** — ключ неверный или отозван. Создайте новый в E2B
  Dashboard; старый удалите.
- **Превью не открывается** — сервер внутри sandbox должен слушать
  `0.0.0.0`, а не `127.0.0.1`.
- **После переключения провайдера старый sandbox не найден** — это ожидаемо:
  состояние сбрасывается по `provider`, создаётся новый компьютер.
- **Закончились часы** — `pause` или `delete` sandbox; локальный бюджет
  откажется создавать новый. E2B не запускает платный план автоматически.
- **История команд после перезапуска сервера** — E2B-адаптер хранит её в
  памяти процесса. Пока sandbox жив, лог фонового сервера лежит в
  `/tmp/freeagent/<id>.log`; после перезапуска используйте `cloud_exec` с
  `tail`, если нужен старый вывод.

## 8. Совместимость

E2B-адаптер реализует тот же набор операций, что TaskCloud: lifecycle, exec,
файлы, порты, логи, лимиты. Поэтому без изменений работают:

- Telegram-бот (`/computer`, `/cloud`, кнопки);
- REST API (`/api/cloud`, `/api/projects/{id}/cloud/*`);
- `cloud_*` инструменты mini-engine, multi-agent engine и веб-платформы;
- локальный бюджет и сообщения об ошибках (с именем выбранного провайдера).
