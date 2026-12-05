# Пошаговый запуск Telegram-бота и TaskCloud

Этот документ описывает запуск **существующего** Free-Ares: веб-платформа и
API остаются основой, Telegram-бот — только фронтенд к тому же движку, а
TaskCloud — облачный Linux-компьютер для агентов. Если нужен E2B вместо
TaskCloud, используйте [`docs/e2b-cloud-setup.md`](e2b-cloud-setup.md); Telegram,
API и инструменты агентов остаются теми же.

> Статус проверки в этом репозитории: `300` автотестов проходят, сервер
> стартует, локальный логин и `/api/health` проверены. Живые Telegram и
> TaskCloud **не проверялись** без реальных `TELEGRAM_BOT_TOKEN` и
> `TASKCLOUD_API_KEY`. Не считайте интеграцию рабочей, пока не выполните
> раздел «Проверка с настоящими ключами».

## 0. Что понадобится

| Что | Где взять | Обязательно |
|---|---|---|
| Python 3.12+ | python.org / система | да |
| `OPENROUTER_API_KEY` | https://openrouter.ai/keys | да для работы моделей |
| `TELEGRAM_BOT_TOKEN` | @BotFather в Telegram | да для бота |
| Ваш numeric Telegram ID | @userinfobot | да для allowlist |
| `TASKCLOUD_API_KEY` | кабинет TaskCloud → API keys | да для облачного ПК |
| `E2B_API_KEY` | E2B Dashboard → API keys | альтернатива TaskCloud |
| `GITHUB_TOKEN` | GitHub → Settings → Developer settings | нет, для GitHub-инструментов |
| Домен + HTTPS | Caddy/Nginx/платформа | для публичного доступа к веб-UI |

Ключи не храните в Git. `.env` уже в `.gitignore`; права должны быть `600`.

## 1. Установка и локальный сервер

```bash
git clone https://github.com/Musaroz2000-ship-it/freeagent.git
cd freeagent
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

Скопируйте пример окружения и заполните значения:

```bash
cp .env.example .env
chmod 600 .env
```

Минимум для первого запуска:

```dotenv
OPENROUTER_API_KEY=...
FREEAGENT_ADMIN_PASSWORD=придумайте-длинный-пароль
FREEAGENT_DATA_DIR=./data

TELEGRAM_BOT_TOKEN=...
FREEAGENT_TELEGRAM_ALLOWED_IDS=123456789
FREEAGENT_API_URL=http://127.0.0.1:8000
FREEAGENT_API_USER=admin
FREEAGENT_API_PASSWORD=тот-же-пароль-что-и-FREEAGENT_ADMIN_PASSWORD

TASKCLOUD_API_KEY=...
FREEAGENT_CLOUD_ENABLED=1
```

Загрузите переменные в текущую оболочку и запустите API:

```bash
set -a; . ./.env; set +a
freeagent serve --host 127.0.0.1 --port 8000 --data-dir ./data
```

Проверьте в другом терминале:

```bash
curl -s http://127.0.0.1:8000/api/health | python -m json.tool
```

Ожидаемо: `"status": "ok"`, `"product": "Free-Ares"`, а при заданном
`TASKCLOUD_API_KEY` — `"cloud_configured": true`.

Если `FREEAGENT_ADMIN_PASSWORD` не задан, сервер создаёт
`data/admin-password.txt` (строка `admin:...`, права `0600`). Бот умеет читать
этот файл, если `FREEAGENT_API_PASSWORD` пуст и `FREEAGENT_DATA_DIR` указывает
на каталог сервера.

## 2. Telegram-бот

### 2.1. Получите токен и ID

1. Откройте @BotFather → `/newbot` → имя и username.
2. Скопируйте токен вида `123456789:AA...` в `TELEGRAM_BOT_TOKEN`.
3. Откройте @userinfobot, отправьте `/start`, возьмите `id` (число).
4. Впишите его в `FREEAGENT_TELEGRAM_ALLOWED_IDS`. Несколько ID — через запятую.

Бот **отказывается стартовать с пустым allowlist**: это личный бот, а не
публичный сервис.

### 2.2. Запустите

При работающем API:

```bash
set -a; . ./.env; set +a
freeagent telegram --api-url http://127.0.0.1:8000 --data-dir ./data
```

Ожидаемо в логе:

```text
Free-Ares Telegram bot polling http://127.0.0.1:8000 (allowed IDs: [123456789])
```

Не запускайте два процесса с одним токеном: Telegram вернёт `409 Conflict`
на `getUpdates`.

### 2.3. Проверьте команды

В Telegram:

1. `/start` — бот отвечает и показывает меню.
2. `/plan создать сайт магазина` — план без запросов к моделям.
3. `/new demo` — создать проект.
4. Отправьте текстом `создай hello.py, который печатает hello` — запустится
   обычный run.
5. `/status`, `/files`, `/download hello.py`.
6. `/models`, `/model auto`.
7. `/run pwd` — локальная команда в проекте.
8. `/github` — текущий режим GitHub; `/github write` — разрешить запись.

## 3. TaskCloud

### 3.1. Ключ и бесплатный тариф

1. Зарегистрируйтесь на https://task.cloud (бесплатный план, без карты).
2. Создайте API key в кабинете. Ключ начинается с `taskcloud_sk_`.
3. Впишите его в `TASKCLOUD_API_KEY` на сервере (не в боте).
4. Перезапустите `freeagent serve`, чтобы `CloudService` увидел ключ.

Бесплатный план: **20 одноразовых часов** `default` (4 vCPU, 8 GB RAM,
50 GB), после чего создание новых sandbox блокируется. Код никогда не
переключается на платный план сам.

### 3.2. Проверьте аккаунт без создания VM

```bash
set -a; . ./.env; set +a
freeagent cloud status
```

Команда только читает `/account` и `/limits`. Ожидаемо: `plan: "free"`,
`free_hours_remaining`, `can_create: true`.

Если вывод `TaskCloud is not configured`, ключ не попал в окружение или
`FREEAGENT_CLOUD_ENABLED=0`.

### 3.3. Первый облачный компьютер

Через бота:

```text
/new cloud-demo
/computer ensure
/cloud uname -a
/cloud python3 --version
```

`/computer ensure` создаёт/будит VM, `/cloud` выполняет команду на ней.
Агент во время обычного run сам вызывает `cloud_sync`, `cloud_exec`,
`cloud_start_server` и возвращает HTTPS-ссылку вида
`https://....taskhost.cloud`.

Через CLI (без агента):

```bash
freeagent cloud ensure -p ./projects/cloud-demo
freeagent cloud status -p ./projects/cloud-demo
freeagent cloud pause  -p ./projects/cloud-demo
```

`ensure` создаёт sandbox, но не синхронизирует файлы; синхронизацию делает
агент или `cloud_sync` tool.

### 3.4. Ограничения, которые не нужно обходить

- `TASKCLOUD_ALLOW_PAID=0` — платные планы отклоняются.
- `TASKCLOUD_SIZE=default` — другой размер не запрашивается без `ALLOW_PAID=1`.
- `TASKCLOUD_IDLE_SECONDS=120` — VM сама засыпает и перестаёт тратить часы.
- `TASKCLOUD_TTL_SECONDS=604800` — sandbox не живёт дольше 7 дней.
- `TASKCLOUD_RESERVE_HOURS=0.25` — не стартовать, если осталось меньше резерва.
- `TASKCLOUD_MAX_SESSION_MINUTES=60` — длинная сессия останавливается.
- `FREEAGENT_DAILY_REQUESTS=50` — дневной лимит запросов к бесплатным моделям.

Проверка остатка и пауза:

```text
/computer
/computer pause
```

## 4. Preflight-проверка конфигурации

Скрипт только читает: не создаёт VM, не отправляет сообщения, не печатает
токены.

```bash
set -a; . ./.env; set +a
python scripts/preflight_telegram_taskcloud.py
```

Он проверяет Python, зависимости, `/api/health`, логин в API, `getMe` для
Telegram, allowlist и `GET /limits` TaskCloud.

Без ключей ожидаемы предупреждения (`WARN`) и код выхода `0`; с ключами все
строки должны быть `OK`. Код `1` означает, что бот не готов к запуску.

## 5. Деплой

### 5.1. Docker: веб-платформа

```bash
docker build -t free-ares .
docker run -d --name free-ares-web \
  -p 8000:8000 \
  -v free-ares-data:/data \
  --env-file .env \
  free-ares
```

Образ собирает фронтенд и ставит `requirements.txt` (FastAPI, Uvicorn,
openhands-sdk). Данные — в `/data`; без volume они исчезнут при пересоздании
контейнера.

### 5.2. Docker: бот рядом с сервером

Бот — отдельный процесс, но тот же образ:

```bash
docker network create free-ares-net 2>/dev/null || true
docker run -d --name free-ares-bot \
  --network free-ares-net \
  -v free-ares-data:/data \
  --env-file .env \
  -e FREEAGENT_API_URL=http://free-ares-web:8000 \
  -e FREEAGENT_DATA_DIR=/data \
  free-ares \
  python -m freeagent telegram --api-url http://free-ares-web:8000
```

Если бот и сервер используют один volume, `FREEAGENT_API_PASSWORD` можно не
задавать: бот прочитает `/data/admin-password.txt`. Иначе задайте пароль явно.

### 5.3. systemd на VPS

`/etc/free-ares.env` (права `600`, владелец сервисного пользователя):

```dotenv
OPENROUTER_API_KEY=...
FREEAGENT_ADMIN_PASSWORD=...
FREEAGENT_DATA_DIR=/var/lib/free-ares
TELEGRAM_BOT_TOKEN=...
FREEAGENT_TELEGRAM_ALLOWED_IDS=123456789
FREEAGENT_API_URL=http://127.0.0.1:8000
FREEAGENT_API_PASSWORD=...
TASKCLOUD_API_KEY=...
```

`/etc/systemd/system/free-ares.service`:

```ini
[Unit]
Description=Free-Ares web platform
After=network.target

[Service]
User=freeares
WorkingDirectory=/opt/free-ares
EnvironmentFile=/etc/free-ares.env
ExecStart=/opt/free-ares/.venv/bin/freeagent serve --host 127.0.0.1 --port 8000 --data-dir /var/lib/free-ares
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

`/etc/systemd/system/free-ares-telegram.service`:

```ini
[Unit]
Description=Free-Ares Telegram bot
After=network.target free-ares.service
Requires=free-ares.service

[Service]
User=freeares
WorkingDirectory=/opt/free-ares
EnvironmentFile=/etc/free-ares.env
ExecStart=/opt/free-ares/.venv/bin/freeagent telegram --api-url http://127.0.0.1:8000 --data-dir /var/lib/free-ares
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now free-ares free-ares-telegram
sudo systemctl status free-ares free-ares-telegram
```

Для HTTPS поставьте Caddy/Nginx перед `127.0.0.1:8000`; боту HTTPS не нужен,
он ходит по локальной сети.

### 5.4. Render

`render.yaml` — blueprint для веб-сервиса. В Render задайте секреты
`OPENROUTER_API_KEY`, `FREEAGENT_ADMIN_PASSWORD`, `TASKCLOUD_API_KEY`.
`TASKCLOUD_API_KEY` уже помечен `sync: false`.

Важно: бесплатный Render Web Service засыпает и не подходит для
круглосуточного polling-бота. Бота запускайте на always-on VPS/systemd или на
платном background worker. Не добавляйте Telegram-токен в публичный
`render.yaml`.

## 6. Проверка с настоящими ключами

Выполняйте по порядку и фиксируйте результат:

1. `python -m pytest -q` → `300 passed`.
2. `python scripts/preflight_telegram_taskcloud.py` → нет `FAIL`.
3. `curl /api/health` → `cloud_configured: true`.
4. Telegram: `/start`, `/plan`, `/new`, текстовая задача, `/status`, `/files`.
5. Telegram: `/computer ensure`, затем `/cloud uname -a` → ответ Ubuntu.
6. TaskCloud dashboard: sandbox существует, свободные часы уменьшаются.
7. `/computer pause` → sandbox переходит в `paused`, расход часов останавливается.
8. Запустите одну задачу с облачной проверкой и убедитесь, что в ответе есть
   HTTPS-ссылка `taskhost.cloud`.
9. Проверьте, что в логах и в Git нет токенов.

Только после этих шагов можно утверждать, что Telegram и TaskCloud работают
живьём. Автотесты с fake-transport этого не заменяют.

## 7. Диагностика

| Симптом | Причина и действие |
|---|---|
| `TELEGRAM_BOT_TOKEN is not set` | токен не экспортирован в окружение процесса |
| `FREEAGENT_TELEGRAM_ALLOWED_IDS is empty` | добавьте numeric ID, иначе бот не стартует |
| Бот молчит, в логе `409 Conflict` | запущен второй polling-процесс с тем же токеном |
| `login rejected with HTTP 401` | `FREEAGENT_API_PASSWORD` не совпадает с паролем сервера |
| `TaskCloud is not configured` | нет `TASKCLOUD_API_KEY` или `FREEAGENT_CLOUD_ENABLED=0` |
| `402` / `free hours` | закончились бесплатные часы; код не купит платный план |
| `paid plan is refused` | аккаунт не free; используйте free-аккаунт или явно `TASKCLOUD_ALLOW_PAID=1` |
| `cloud_configured: false` | сервер запущен без ключа; перезапустите после экспорта |
| Нет preview-ссылки | проверьте `cloud_start_server`, порт и `cloud_logs` |
| `429` при запуске run | исчерпан `FREEAGENT_DAILY_REQUESTS`; подождите сутки |

## 8. Безопасность

- Бот имеет доступ к терминалу, файлам, GitHub и облачной VM. Держите
  allowlist минимальным.
- Не публикуйте `.env`, `data/`, `admin-password.txt`, `telegram-state.json`.
- Токены передавайте только через переменные окружения/секреты платформы.
- `chmod 600 .env`; сервис — не от root.
- При утечке отзовите ключ в Telegram/TaskCloud/OpenRouter и перевыпустите.
- `FREEAGENT_GITHUB_MODE=read` по умолчанию; включайте `write`/`push` только
  когда это действительно нужно.
