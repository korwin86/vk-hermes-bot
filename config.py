"""
Конфигурация бота.
Читает переменные окружения из ~/.hermes/.env
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Путь к .env файлу (не трогаем, только читаем)
ENV_PATH = Path.home() / ".hermes" / ".env"

# Загружаем переменные окружения
if ENV_PATH.exists():
    load_dotenv(dotenv_path=ENV_PATH)
else:
    raise FileNotFoundError(f"Файл .env не найден по пути: {ENV_PATH}")

# VK Bot настройки
VK_API_KEY = os.getenv("VK_API_KEY")
VK_GROUP_ID = os.getenv("VK_GROUP_ID")

if not VK_API_KEY:
    raise ValueError("VK_API_KEY не найден в ~/.hermes/.env")

if not VK_GROUP_ID:
    raise ValueError("VK_GROUP_ID не найден в ~/.hermes/.env")

# Hermes API настройки
API_SERVER_KEY = os.getenv("API_SERVER_KEY")
API_SERVER_HOST = os.getenv("API_SERVER_HOST", "localhost")
API_SERVER_PORT = os.getenv("API_SERVER_PORT", "8642")

if not API_SERVER_KEY:
    raise ValueError("API_SERVER_KEY не найден в ~/.hermes/.env")

# Собираем полный URL Hermes API
HERMES_API_URL = f"http://{API_SERVER_HOST}:{API_SERVER_PORT}/v1/chat/completions"

# Путь к файлу состояния
PROJECT_DIR = Path(__file__).parent
STATE_FILE_PATH = PROJECT_DIR / "vk_bot_state.json"
LOG_FILE_PATH = PROJECT_DIR / "vk_bot.log"

# Настройки таймаута сессии (в минутах)
SESSION_TIMEOUT_MINUTES = 10

# Модель для Hermes
HERMES_MODEL = "hermes-agent"
