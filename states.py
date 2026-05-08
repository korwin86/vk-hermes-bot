"""
Состояния сессий для VK бота.
Используется для отслеживания статуса сообщений при пересылке в Hermes.
"""

from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime
from typing import Optional


class SessionStatus(Enum):
    """Статусы сессии/сообщения"""
    PENDING = "pending"
    SENT_TO_HERMES = "sent_to_hermes"
    ANSWERED = "answered"


@dataclass
class SessionState:
    """Состояние сессии для одного peer_id"""
    session_id: str
    peer_id: int
    status: SessionStatus = SessionStatus.PENDING
    last_message: str = ""
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    timeout_minutes: int = 10
    # Runs API
    run_id: Optional[str] = None          # Текущий run_id (для отмены)
    run_created_at: Optional[datetime] = None  # Время создания run

    def to_dict(self) -> dict:
        """Сериализация в словарь для JSON"""
        return {
            "session_id": self.session_id,
            "peer_id": self.peer_id,
            "status": self.status.value,
            "last_message": self.last_message,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "timeout_minutes": self.timeout_minutes,
            "run_id": self.run_id,
            "run_created_at": self.run_created_at.isoformat() if self.run_created_at else None,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SessionState":
        """Десериализация из словаря"""
        run_created_at = None
        if data.get("run_created_at"):
            try:
                run_created_at = datetime.fromisoformat(data["run_created_at"])
            except (ValueError, TypeError):
                pass
        return cls(
            session_id=data["session_id"],
            peer_id=data["peer_id"],
            status=SessionStatus(data["status"]),
            last_message=data.get("last_message", ""),
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            timeout_minutes=data.get("timeout_minutes", 10),
            run_id=data.get("run_id"),
            run_created_at=run_created_at,
        )

    def is_expired(self) -> bool:
        """Проверка истечения таймаута (10 минут по умолчанию)"""
        delta = datetime.now() - self.updated_at
        return delta.total_seconds() > (self.timeout_minutes * 60)

    def update_status(self, status: SessionStatus, message: str = ""):
        """Обновление статуса сессии"""
        self.status = status
        self.updated_at = datetime.now()
        if message:
            self.last_message = message
