"""Сессии пользователей: настройки, история диалога, состояние сжатия."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from chat_bot.compression import CompressionState
from chat_bot.messages import MAX_IMAGE_MESSAGES, Message, Role
from chat_bot.settings import UserSettings


@dataclass
class Session:
    settings: UserSettings
    defaults: UserSettings
    history: list[Message] = field(default_factory=list)
    compression: CompressionState = field(default_factory=CompressionState)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Ожидаемый следующий текст от пользователя (например, system prompt).
    pending_input: str | None = None

    def add(
        self,
        role: Role,
        content: str,
        max_history: int,
        images: list[str] | None = None,
    ) -> None:
        self.history.append(Message(role=role, content=content, images=images or []))
        self.history = trim(self.history, max_history)
        self._forget_old_images()

    def _forget_old_images(self) -> None:
        """Оставить картинки только у последних MAX_IMAGE_MESSAGES сообщений.

        base64-картинка весит мегабайты, а история — это память процесса.
        Старые изображения модели всё равно не нужны: их смысл уже
        зафиксирован в ответах ассистента (и в сводке компрессии).
        """
        with_images = [m for m in self.history if m.has_images]
        for stale in with_images[:-MAX_IMAGE_MESSAGES]:
            stale.images = []

    def reset_history(self) -> None:
        self.history.clear()
        self.compression.clear()

    def reset_settings(self) -> None:
        self.settings.reset_to(self.defaults)


def trim(history: list[Message], max_history: int) -> list[Message]:
    """Оставить последние max_history сообщений (жёсткий потолок)."""
    if max_history < 1:
        raise ValueError("max_history должен быть >= 1")
    if len(history) <= max_history:
        return history
    return history[-max_history:]


class SessionStore:
    def __init__(self, defaults: UserSettings, max_history: int) -> None:
        self._defaults = defaults
        self._max_history = max_history
        self._sessions: dict[int, Session] = {}

    @property
    def max_history(self) -> int:
        return self._max_history

    @property
    def defaults(self) -> UserSettings:
        return self._defaults

    def get(self, user_id: int) -> Session:
        session = self._sessions.get(user_id)
        if session is None:
            session = Session(
                settings=UserSettings(
                    model=self._defaults.model,
                    system=self._defaults.system,
                    reasoning_effort=self._defaults.reasoning_effort,
                    max_tokens=self._defaults.max_tokens,
                    compression_on=self._defaults.compression_on,
                    keep_recent=self._defaults.keep_recent,
                ),
                defaults=self._defaults,
            )
            self._sessions[user_id] = session
        return session
