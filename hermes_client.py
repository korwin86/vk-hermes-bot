"""
Клиент для общения с Hermes Agent API через Runs API.
Поддержка: создание run, streaming событий (tool progress + текст), отмена.
"""

import asyncio
import httpx
import json
import logging
import time
from typing import Optional, AsyncGenerator, Dict, Any

from config import HERMES_API_URL, API_SERVER_KEY, HERMES_MODEL, API_SERVER_HOST, API_SERVER_PORT

logger = logging.getLogger(__name__)

# Базовый URL без пути к эндпоинту
HERMES_BASE_URL = f"http://{API_SERVER_HOST}:{API_SERVER_PORT}"

# Типы событий из SSE потока
ToolEvent = Dict[str, Any]  # {"tool": str, "emoji": str, "label": str, "status": str}
TextChunk = str


class RunEvent:
    """Событие из SSE потока run"""
    def __init__(self, event_type: str, data: Any):
        self.event_type = event_type  # "tool.progress", "text", "done", "error"
        self.data = data


class HermesClient:
    """HTTP клиент для Hermes API через Runs endpoint"""

    def __init__(self, timeout: int = 300):
        self.base_url = HERMES_BASE_URL
        self.headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {API_SERVER_KEY}"
        }
        self.timeout = timeout

    async def create_run(
        self,
        session_id: str,
        message: str,
        model: str = HERMES_MODEL
    ) -> Optional[str]:
        """
        Создать run через /v1/runs API.

        Returns:
            run_id или None если ошибка
        """
        payload = {
            "model": model,
            "input": message,
        }

        headers = self.headers.copy()
        headers["X-Hermes-Session-Id"] = session_id

        try:
            logger.debug(f"Создание run: session={session_id}, msg={message[:50]}...")

            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.base_url}/v1/runs",
                    json=payload,
                    headers=headers
                )
                response.raise_for_status()
                result = response.json()
                run_id = result.get("run_id") or result.get("id")

                logger.info(f"Run создан: run_id={run_id}, session={session_id}")
                return run_id

        except httpx.HTTPError as e:
            logger.error(f"HTTP ошибка при создании run: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"Статус: {e.response.status_code}, тело: {e.response.text}")
            return None

        except (KeyError, json.JSONDecodeError) as e:
            logger.error(f"Ошибка парсинга ответа при создании run: {e}")
            return None

        except Exception as e:
            logger.error(f"Неожиданная ошибка при создании run: {e}")
            return None

    async def get_run_status(self, run_id: str) -> Optional[str]:
        """
        Получить статус run.

        Returns:
            статус (started/running/completed/failed/cancelled) или None
        """
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.get(
                    f"{self.base_url}/v1/runs/{run_id}",
                    headers=self.headers
                )
                response.raise_for_status()
                result = response.json()
                status = result.get("status")
                logger.debug(f"Статус run {run_id}: {status}")
                return status

        except Exception as e:
            logger.error(f"Ошибка получения статуса run {run_id}: {e}")
            return None

    async def cancel_run(self, run_id: str) -> bool:
        """
        Отменить run через POST /v1/runs/{run_id}/stop.

        Returns:
            True если успешно отменён
        """
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.post(
                    f"{self.base_url}/v1/runs/{run_id}/stop",
                    headers=self.headers
                )
                response.raise_for_status()
                logger.info(f"Run отменён: run_id={run_id}")
                return True

        except httpx.HTTPError as e:
            logger.error(f"HTTP ошибка при отмене run {run_id}: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"Статус: {e.response.status_code}, тело: {e.response.text}")
            return False

        except Exception as e:
            logger.error(f"Ошибка при отмене run {run_id}: {e}")
            return False

    async def stream_events(
        self,
        run_id: str,
        session_id: str
    ) -> AsyncGenerator[RunEvent, None]:
        """
        Подписаться на SSE события run.

        Формат событий от /v1/runs/{id}/events:
        data: {"event": "tool.started", "tool": "read_file", "preview": "/etc/hostname"}
        data: {"event": "tool.completed", "tool": "read_file", "duration": 0.8}
        data: {"event": "message.delta", "delta": "текст"}
        data: {"event": "run.completed", "output": "полный текст"}

        Yields:
            RunEvent с типом:
            - "tool.running"  → data: {"tool": str, "label": str}
            - "tool.done"     → data: {"tool": str}
            - "text"          → data: str (чанк текста)
            - "done"          → data: None
            - "error"         → data: str (сообщение об ошибке)
        """
        # Emoji для инструментов
        TOOL_EMOJI = {
            "read_file": "📖",
            "write_file": "✏️",
            "patch": "🔧",
            "terminal": "💻",
            "search_files": "🔍",
            "browser_navigate": "🌐",
            "browser_click": "🖱️",
            "browser_snapshot": "📸",
            "browser_vision": "👁️",
            "vision_analyze": "🔬",
            "delegate_task": "🤝",
            "cronjob": "⏰",
            "skill_view": "📚",
            "skill_manage": "🛠️",
            "memory": "🧠",
            "send_message": "📨",
            "clarify": "❓",
            "mcp_searxng_web_search": "🌍",
            "mcp_searxng_web_url_read": "📡",
            "execute_code": "🐍",
        }

        try:
            logger.debug(f"Подписка на события: run_id={run_id}")

            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream(
                    "GET",
                    f"{self.base_url}/v1/runs/{run_id}/events",
                    headers=self.headers
                ) as response:
                    response.raise_for_status()

                    async for line in response.aiter_lines():
                        if not line or not line.startswith("data: "):
                            continue

                        data_str = line[6:]

                        try:
                            data = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue

                        event_type = data.get("event", "")

                        if event_type == "tool.started":
                            tool_name = data.get("tool", "unknown")
                            preview = data.get("preview", "")
                            emoji = TOOL_EMOJI.get(tool_name, "⚙️")
                            logger.info(f"Tool started: {tool_name} {preview}")
                            yield RunEvent("tool.running", {
                                "tool": tool_name,
                                "emoji": emoji,
                                "label": preview,
                            })

                        elif event_type == "tool.completed":
                            tool_name = data.get("tool", "unknown")
                            error = data.get("error", False)
                            duration = data.get("duration", 0)
                            logger.info(f"Tool done: {tool_name} ({duration:.1f}s, error={error})")
                            yield RunEvent("tool.done", {"tool": tool_name})

                        elif event_type == "message.delta":
                            delta = data.get("delta", "")
                            if delta:
                                yield RunEvent("text", delta)

                        elif event_type == "run.completed":
                            logger.info(f"Run завершён: run_id={run_id}")
                            output = data.get("output", "")
                            yield RunEvent("done", output)
                            break

                        elif event_type == "run.failed":
                            error_msg = data.get("error", "Unknown error")
                            logger.error(f"Run failed: run_id={run_id}, error={error_msg}")
                            yield RunEvent("error", f"Задача завершилась с ошибкой: {error_msg}")
                            break

                        elif event_type == "run.cancelled":
                            logger.info(f"Run отменён: run_id={run_id}")
                            yield RunEvent("done", None)
                            break

                        elif event_type == "reasoning.available":
                            # Игнорируем — это внутреннее событие
                            pass

        except httpx.HTTPError as e:
            logger.error(f"HTTP ошибка при streaming run {run_id}: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"Статус: {e.response.status_code}, тело: {e.response.text}")
            yield RunEvent("error", str(e))

        except asyncio.TimeoutError:
            logger.error(f"Таймаут при streaming run {run_id}")
            yield RunEvent("error", "Запрос не был обработан за отведённое время")

        except Exception as e:
            logger.error(f"Ошибка при streaming run {run_id}: {e}")
            yield RunEvent("error", str(e))


# Глобальный экземпляр клиента
hermes_client = HermesClient()