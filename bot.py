"""
VK Bot для пересылки сообщений в Hermes Agent и обратно.
Использует vkbottle + Long Poll + Runs API (tool progress + отмена).
"""

import asyncio
import logging
import time
from pathlib import Path
from datetime import datetime

from vkbottle import Bot
from vkbottle.bot import Message

from config import VK_API_KEY, VK_GROUP_ID, LOG_FILE_PATH
from hermes_client import hermes_client, RunEvent
from state_manager import state_manager, SessionStatus

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE_PATH, encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Инициализация бота
bot = Bot(token=VK_API_KEY)

# Настройки мониторинга
TOOL_TIMEOUT_SECS = 60       # Сколько секунд tool может быть в running перед предупреждением
HEARTBEAT_INTERVAL_SECS = 5  # Интервал обновления статуса "печатает..."


async def keep_typing_status(peer_id: int, stop_event: asyncio.Event, interval: int = HEARTBEAT_INTERVAL_SECS):
    """Поддерживает статус 'печатает...' пока не будет установлен stop_event"""
    while not stop_event.is_set():
        try:
            await bot.api.messages.set_activity(peer_id=peer_id, type="typing")
        except Exception as e:
            logger.debug(f"Не удалось обновить статус 'печатает...': {e}")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


async def handle_hermes_response(message: Message, session_id: str, user_text: str):
    """Отправить сообщение в Hermes через Runs API с отслеживанием прогресса"""

    # Создаём run
    run_id = await hermes_client.create_run(session_id, user_text)
    if not run_id:
        error_msg = "⚠️ Не удалось создать задачу. Проверьте подключение к Hermes."
        await message.answer(error_msg)
        logger.error(f"Не удалось создать run: peer_id={message.peer_id}")
        return

    # Сохраняем run_id в сессии
    session = state_manager.get_session(message.peer_id)
    if session:
        session.run_id = run_id
        session.run_created_at = datetime.now()
        session.update_status(SessionStatus.SENT_TO_HERMES, user_text)
        await state_manager.save_all()

    # Событие для остановки статуса "печатает..."
    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(
        keep_typing_status(message.peer_id, stop_typing)
    )

    # Отправляем начальное сообщение
    status_msg = await message.answer("⏳ Обработка запроса...")
    status_message_id = status_msg.get("message", {}).get("id") if isinstance(status_msg, dict) else None

    # Состояние мониторинга
    full_answer = ""
    final_output = ""  # output из run.completed — авторитетный ответ
    last_tool_start = 0  # Время начала текущего tool
    tool_warned = False   # Было ли уже предупреждение о зависании
    current_tool_info = None
    last_progress_msg_id = None  # ID последнего сообщения с прогрессом

    try:
        async for event in hermes_client.stream_events(run_id, session_id):
            if event.event_type == "tool.running":
                # Tool начал работу — новое сообщение
                tool_info = event.data
                tool_name = tool_info.get("tool", "unknown")
                emoji = tool_info.get("emoji", "⚙️")
                label = tool_info.get("label", "")

                label_str = f" — {label}" if label else ""
                progress_text = f"{emoji} {tool_name}{label_str}..."
                logger.info(f"Отправка прогресса: text={progress_text!r}, peer_id={message.peer_id}")

                # Шлём новое сообщение с прогрессом
                try:
                    prog_msg = await bot.api.messages.send(
                        peer_id=message.peer_id,
                        message=progress_text,
                        random_id=int(time.time() * 1000)
                    )
                    last_progress_msg_id = prog_msg.get("message", {}).get("id") if isinstance(prog_msg, dict) else None
                    logger.info(f"Прогресс отправлен: msg_id={last_progress_msg_id}")
                except Exception as e:
                    logger.warning(f"Не удалось отправить прогресс tool: {e}")

                last_tool_start = time.time()
                tool_warned = False
                current_tool_info = tool_info

            elif event.event_type == "tool.done":
                # Tool завершён
                current_tool_info = None
                tool_warned = False

            elif event.event_type == "text":
                # Текстовый чанк — накапливаем (не используем для финального ответа)
                chunk = event.data
                full_answer += chunk

            elif event.event_type == "done":
                # Run завершён — берём output из run.completed (авторитетный)
                if event.data:
                    final_output = str(event.data)
                break

            elif event.event_type == "error":
                # Ошибка
                error_msg = f"⚠️ Ошибка: {event.data}"
                stop_typing.set()
                await typing_task
                await message.answer(error_msg)
                logger.error(f"Ошибка в run {run_id}: {event.data}")
                return

            # Проверка на зависание tool
            if current_tool_info and not tool_warned:
                elapsed = time.time() - last_tool_start
                if elapsed > TOOL_TIMEOUT_SECS:
                    tool_name = current_tool_info.get("tool", "unknown")
                    warn_text = f"⚠️ Инструмент '{tool_name}' работает уже {int(elapsed)} сек.\nЕсли ничего не произойдёт — попробуйте /cancel"
                    await message.answer(warn_text)
                    tool_warned = True
                    logger.warning(f"Tool '{tool_name}' работает долго ({elapsed:.0f}s): run_id={run_id}")

        # Успешное завершение — отправляем ответ
        stop_typing.set()
        await typing_task

        # Приоритет: накопленный текст из дельт > output из run.completed
        # run.completed.output может содержать дублированный текст
        answer = full_answer if full_answer else final_output

        # Защита от дублей: если ответ явно повторяется, обрезать
        if answer:
            mid = len(answer) // 2
            # Проверяем, что первая и вторая половина почти одинаковые
            if mid > 50 and answer[:mid].strip() == answer[mid:].strip():
                answer = answer[:mid].strip()
                logger.info(f"Детект дубля в ответе, обрезано до {len(answer)}")

        if answer:
            await message.answer(answer)
            logger.info(f"Ответ отправлен: peer_id={message.peer_id}, len={len(answer)}, source={'deltas' if full_answer else 'run.completed'}")
        else:
            await message.answer("✅ Задача выполнена (без текстового ответа)")

        # Обновляем статус
        state_manager.update_session_status(message.peer_id, SessionStatus.ANSWERED)

    except asyncio.TimeoutError:
        stop_typing.set()
        await typing_task
        error_msg = "⚠️ Запрос не был обработан за отведённое время. Попробуйте /new"
        await message.answer(error_msg)
        logger.error(f"Таймаут: peer_id={message.peer_id}, run_id={run_id}")
        state_manager.update_session_status(message.peer_id, SessionStatus.PENDING)

    except Exception as e:
        stop_typing.set()
        await typing_task
        error_msg = f"⚠️ Ошибка: {str(e)[:100]}"
        await message.answer(error_msg)
        logger.error(f"Ошибка: peer_id={message.peer_id}, err={e}")
        state_manager.update_session_status(message.peer_id, SessionStatus.PENDING)

    # Очищаем run_id
    session = state_manager.get_session(message.peer_id)
    if session:
        session.run_id = None
        session.run_created_at = None
    await state_manager.save_all()


async def handle_cancel(peer_id: int, message: Message):
    """Отменить текущий run"""
    session = state_manager.get_session(peer_id)

    if not session:
        await message.answer("❌ Активной сессии нет")
        return

    if not session.run_id:
        await message.answer("❌ Нет активного процесса для отмены")
        return

    run_id = session.run_id
    logger.info(f"Отмена run: run_id={run_id}, peer_id={peer_id}")

    success = await hermes_client.cancel_run(run_id)

    if success:
        await message.answer(f"✅ Задача отменена (run_id={run_id[:8]}...)")
        session.run_id = None
        session.run_created_at = None
        session.update_status(SessionStatus.PENDING)
        await state_manager.save_all()
        logger.info(f"Run отменён: run_id={run_id}")
    else:
        await message.answer("⚠️ Не удалось отменить задачу. Возможно, она уже завершена.")
        logger.error(f"Не удалось отменить run: run_id={run_id}")


@bot.on.message()
async def message_handler(message: Message):
    """Обработчик всех сообщений"""
    text = message.text.strip()

    if not text:
        return

    # Помечаем как прочитанное
    try:
        await bot.api.messages.mark_as_read(peer_id=message.peer_id)
    except Exception as e:
        logger.warning(f"Не удалось пометить как прочитанное: {e}")

    # Команда /new — сброс сессии
    if text.lower() == "/new":
        new_session = state_manager.reset_session(message.peer_id)
        await message.answer(
            f"✅ Новая сессия создана!\n"
            f"Session ID: `{new_session.session_id}`\n"
            f"Готов к работе."
        )
        logger.info(f"/new: peer_id={message.peer_id}, session={new_session.session_id}")
        return

    # Команда /cancel — отмена текущего run
    if text.lower() == "/cancel":
        await handle_cancel(message.peer_id, message)
        return

    # Получаем или создаём сессию
    session = state_manager.get_session(message.peer_id)
    if not session:
        session = state_manager.create_session(message.peer_id)

    # Обрабатываем сообщение
    await handle_hermes_response(message, session.session_id, text)


@bot.error_handler.register_undefined_error_handler
async def error_handler(e: Exception):
    """Обработчик всех необработанных ошибок"""
    logger.error(f"Ошибка в боте: {e}")


async def startup_check():
    """Проверка при запуске — сброс повисших сессий и отмена активных run"""
    logger.info("Запуск проверки повисших сессий...")
    reset_count = await state_manager.reset_expired_sessions()

    # Отменяем все активные run из повисших сессий
    all_sessions = state_manager.get_all_sessions()
    for peer_id, session in all_sessions.items():
        if session.run_id:
            logger.info(f"Отмена повисшего run: run_id={session.run_id}, peer_id={peer_id}")
            await hermes_client.cancel_run(session.run_id)
            session.run_id = None
            session.run_created_at = None

    if reset_count > 0:
        await state_manager.save_all()
        logger.info(f"Сброшено повисших сессий: {reset_count}")
    else:
        logger.info("Повисших сессий не найдено")


def main():
    """Точка входа"""
    logger.info("=" * 50)
    logger.info("Запуск VK Bot для Hermes Agent (Runs API)")
    logger.info("=" * 50)

    # Очистка лога при запуске
    if Path(LOG_FILE_PATH).exists():
        Path(LOG_FILE_PATH).write_text("")
        logger.info("Файл лога очищен")

    # Проверка повисших сессий перед запуском
    asyncio.get_event_loop().run_until_complete(startup_check())

    # Запуск long polling
    logger.info("Запуск Long Poll...")
    try:
        bot.run_forever()
    except KeyboardInterrupt:
        logger.info("Остановка бота...")
    except Exception as e:
        logger.error(f"Критическая ошибка: {e}")
        raise


if __name__ == "__main__":
    main()