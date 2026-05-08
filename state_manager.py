"""
Менеджер состояния сессий.
Работает с vk_bot_state.json для хранения сессий между запусками.
"""

import json
import logging
import aiofiles
from pathlib import Path
from typing import Dict, Optional, List
from uuid import uuid4

from states import SessionState, SessionStatus
from config import STATE_FILE_PATH, SESSION_TIMEOUT_MINUTES

logger = logging.getLogger(__name__)


class StateManager:
    """Управление состоянием сессий в JSON файле"""

    def __init__(self, state_file: Path = STATE_FILE_PATH):
        self.state_file = state_file
        self._sessions: Dict[int, SessionState] = {}
        self._load()

    def _load(self):
        """Загрузка состояний из файла"""
        if not self.state_file.exists():
            logger.info(f"Файл состояния не найден: {self.state_file}")
            self._sessions = {}
            return

        try:
            with open(self.state_file, 'r', encoding='utf-8') as f:
                data = json.load(f)

            self._sessions = {}
            for peer_id_str, session_data in data.items():
                peer_id = int(peer_id_str)
                self._sessions[peer_id] = SessionState.from_dict(session_data)

            logger.info(f"Загружено {len(self._sessions)} сессий из {self.state_file}")

        except (json.JSONDecodeError, KeyError, ValueError) as e:
            logger.error(f"Ошибка загрузки состояния: {e}")
            self._sessions = {}

    async def _save(self):
        """Сохранение состояний в файл"""
        try:
            data = {
                str(peer_id): session.to_dict()
                for peer_id, session in self._sessions.items()
            }

            async with aiofiles.open(self.state_file, 'w', encoding='utf-8') as f:
                await f.write(json.dumps(data, ensure_ascii=False, indent=2))

            logger.debug(f"Состояние сохранено: {len(self._sessions)} сессий")

        except Exception as e:
            logger.error(f"Ошибка сохранения состояния: {e}")

    def get_session(self, peer_id: int) -> Optional[SessionState]:
        """Получить сессию по peer_id"""
        return self._sessions.get(peer_id)

    def create_session(self, peer_id: int) -> SessionState:
        """Создать новую сессию для peer_id"""
        session_id = f"vk_{peer_id}_{uuid4().hex[:6]}"
        session = SessionState(
            session_id=session_id,
            peer_id=peer_id,
            status=SessionStatus.PENDING,
            timeout_minutes=SESSION_TIMEOUT_MINUTES
        )
        self._sessions[peer_id] = session
        logger.info(f"Создана новая сессия: session_id={session_id}, peer_id={peer_id}")
        return session

    def reset_session(self, peer_id: int) -> SessionState:
        """Сбросить сессию (команда /new)"""
        logger.info(f"Сброс сессии для peer_id={peer_id}")
        return self.create_session(peer_id)

    def update_session_status(
        self,
        peer_id: int,
        status: SessionStatus,
        message: str = ""
    ) -> Optional[SessionState]:
        """Обновить статус сессии"""
        session = self._sessions.get(peer_id)
        if session:
            session.update_status(status, message)
        return session

    def get_expired_sessions(self) -> List[SessionState]:
        """Получить все просроченные сессии"""
        return [s for s in self._sessions.values() if s.is_expired()]

    async def reset_expired_sessions(self) -> int:
        """Сбросить повисшие сессии (status=sent_to_hermes с истёкшим таймаутом)"""
        expired = self.get_expired_sessions()
        reset_count = 0

        for session in expired:
            if session.status == SessionStatus.SENT_TO_HERMES:
                logger.warning(
                    f"Сброс повисшей сессии: session_id={session.session_id}, "
                    f"peer_id={session.peer_id}, "
                    f"last_update={session.updated_at}"
                )
                session.update_status(SessionStatus.PENDING)
                reset_count += 1

        if reset_count > 0:
            await self._save()
            logger.info(f"Сброшено повисших сессий: {reset_count}")

        return reset_count

    async def save_all(self):
        """Сохранить все состояния"""
        await self._save()

    def get_all_sessions(self) -> Dict[int, SessionState]:
        """Получить все сессии"""
        return self._sessions.copy()


# Глобальный экземпляр менеджера
state_manager = StateManager()
