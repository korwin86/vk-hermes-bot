# VK Bot для Hermes Agent

Двусторонний бот-мост между VK и Hermes Agent. Пересылает сообщения из VK в Hermes через Runs API с отслеживанием прогресса выполнения инструментов в реальном времени.

## Архитектура

```
VK Пользователь  →  VK Bot (Long Poll)  →  Hermes Agent (Runs API + SSE)  →  Ответ обратно в VK
```

## Структура проекта

```
vk/
├── bot.py              # Точка входа, обработчики сообщений, мониторинг tool'ов
├── config.py           # Загрузка конфига из ~/.hermes/.env
├── states.py           # SessionState, SessionStatus
├── hermes_client.py    # Hermes API: создание run, SSE streaming, отмена
├── state_manager.py    # Персистентность сессий (vk_bot_state.json)
├── requirements.txt    # Зависимости
└── README.md
```

## Зависимость от Hermes Agent

Бот **не является standalone** — он работает как клиент Hermes Agent.

Все секреты хранятся в `~/.hermes/.env` (стандартное место для Hermes):

```env
VK_API_KEY=токен_бота_VK
VK_GROUP_ID=id_группы
API_SERVER_KEY=ключ_доступа_к_Hermes
API_SERVER_HOST=localhost
API_SERVER_PORT=8642
```

Бот читает этот файл через `config.py` и не создаёт собственных `.env`.

## Подготовка сообщества ВКонтакте

Создайте сообщество (группу или паблик), если его ещё нет.

### 1. Включите сообщения

Откройте **Управление → Сообщения** и включите их.

### 2. Создайте API-ключ

Откройте **Управление → Работа с API → Ключи доступа**, нажмите **Создать ключ** и выберите права:

- **Сообщения** — чтение и отправка сообщений
- **Управление сообществом** — необходимо для Bots Long Poll API
- **Фотографии / photos** — обязательно для исходящих изображений (включая результаты `image-edit`)
- **Документы / docs** — обязательно для исходящих файлов, TTS-аудио и голосовых сообщений (VK upload идёт через `docs.getMessagesUploadServer`)

Сохраните полученный токен — он понадобится как `VK_API_KEY`.

### 3. Включите Long Poll API

Откройте **Управление → Работа с API → Long Poll API**:

- Включите Long Poll API
- На вкладке **Типы событий** отметьте **Входящие сообщения**

### 4. Разрешите добавление в чаты (для работы в беседах)

Откройте **Управление → Сообщения → Настройки для бота** и включите **Разрешать добавлять сообщество в чаты**.

## Быстрый старт

```bash
# 1. Клонируй репозиторий
git clone https://github.com/korwin86/vk-hermes-bot.git
cd vk-hermes-bot

# 2. Создай виртуальное окружение и поставь зависимости
python3 -m venv venv
./venv/bin/pip install -r requirements.txt

# 3. Настрой секреты в ~/.hermes/.env
#    VK_API_KEY, VK_GROUP_ID, API_SERVER_KEY, API_SERVER_HOST, API_SERVER_PORT

# 4. Запусти
./venv/bin/python bot.py
```

## Функционал

### Runs API вместо chat/completions

Бот использует `/v1/runs` (создание задачи) + `/v1/runs/{id}/events` (SSE stream) вместо прямого `/v1/chat/completions`. Это даёт:

- **Видимость tool calls** — пользователь видит какие инструменты работает Hermes
- **Отмена задач** — команда `/cancel` останавливает текущий run
- **Прогресс в реальном времени** — эмодзи + название инструмента при старте каждого tool

### Tool progress с эмодзи

При запуске инструмента бот шлёт сообщение в VK:

```
📖 read_file — /etc/hostname...
💻 terminal...
🌍 mcp_searxng_web_search...
🐍 execute_code...
```

Полный маппинг эмодзи → инструмент в `hermes_client.py` (TOOL_EMOJI).

### Мониторинг зависаний

Если tool работает дольше 60 секунд — бот предупреждает:

```
⚠️ Инструмент 'terminal' работает уже 65 сек.
Если ничего не произойдёт — попробуйте /cancel
```

### Дедупликация ответов

Если ответ содержит дублирование (первая половина = вторая), бот автоматически обрезает дубль. Проблема возникает когда `run.completed.output` дублирует накопленные `message.delta` чанки.

### Команды

| Команда | Описание |
|---------|----------|
| `/new` | Сброс текущей сессии, создание новой |
| `/cancel` | Остановка текущего run (POST `/v1/runs/{id}/stop`) |

### SSE события

Бот подписывается на поток `/v1/runs/{id}/events` и обрабатывает:

| Событие | Действие бота |
|---------|---------------|
| `tool.started` | Отправка прогресса в VK (эмодзи + название) |
| `tool.completed` | Сброс состояния tool |
| `message.delta` | Накопление текстового ответа |
| `run.completed` | Отправка финального ответа |
| `run.failed` | Ошибка в VK |
| `run.cancelled` | Run отменён |

### Сессии и таймауты

- Один `peer_id` = одна сессия
- Session ID формат: `vk_{peer_id}_{uuid}`
- Сессии сохраняются в `vk_bot_state.json` между запусками
- Таймаут: 10 минут (повисшие сессии сбрасываются при старте)
- При запуске бот отменяет все активные run из повисших сессий

### Статусы сессий

| Статус | Значение |
|--------|----------|
| `pending` | Ожидание сообщения |
| `sent_to_hermes` | Run создан, ждём ответ |
| `answered` | Ответ получен и отправлен |

## API Hermes (Runs)

### Создание run

```http
POST http://localhost:8642/v1/runs
Content-Type: application/json
Authorization: Bearer {API_SERVER_KEY}
X-Hermes-Session-Id: vk_{peer_id}_{uuid}

{
  "model": "hermes-agent",
  "input": "текст сообщения"
}
```

### Streaming событий

```http
GET http://localhost:8642/v1/runs/{run_id}/events
Authorization: Bearer {API_SERVER_KEY}
```

SSE поток с событиями:

```
data: {"event": "tool.started", "tool": "read_file", "preview": "/etc/hostname"}
data: {"event": "tool.completed", "tool": "read_file", "duration": 0.8}
data: {"event": "message.delta", "delta": "текст ответа"}
data: {"event": "run.completed", "output": "полный ответ"}
```

### Остановка run

```http
POST http://localhost:8642/v1/runs/{run_id}/stop
Authorization: Bearer {API_SERVER_KEY}
```

## Безопасность

- Секреты хранятся только в `~/.hermes/.env` (не в репозитории)
- `.env` не модифицируется, только читается
- API ключи передаются через Authorization header (POST, не GET)
- Логи не содержат секретов (`httpx` логгер на уровне WARNING)
