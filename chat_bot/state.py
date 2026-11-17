"""Сессии пользователей: настройки, история диалога, состояние сжатия."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from chat_bot.compression import CompressionState
from chat_bot.messages import MAX_FILE_MESSAGES, MAX_IMAGE_MESSAGES, Message, Role
from chat_bot.settings import UserSettings
from chat_bot.storage import SessionStorage, dump, restore

logger = logging.getLogger(__name__)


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
        file_parts: list[dict[str, object]] | None = None,
    ) -> None:
        self.history.append(
            Message(
                role=role,
                content=content,
                images=images or [],
                file_parts=file_parts or [],
            )
        )
        self.history = trim(self.history, max_history)
        self._forget_old_images()
        self._forget_old_files()

    def _forget_old_files(self) -> None:
        """File IDs действуют как чувствительные временные ссылки, держим один ход."""
        with_files = [m for m in self.history if m.file_parts]
        for stale in with_files[:-MAX_FILE_MESSAGES]:
            stale.file_parts = []
            note = "[ранее приложенный документ недоступен]"
            stale.content = (
                f"{stale.content}\n{note}".strip() if stale.content else note
            )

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
    def __init__(
        self,
        defaults: UserSettings,
        max_history: int,
        storage: SessionStorage | None = None,
    ) -> None:
        self._defaults = defaults
        self._max_history = max_history
        self._storage = storage
        self._sessions: dict[int, Session] = {}
        # Чаты, чья сессия уже прочитана с диска (или заведена заново).
        self._loaded: set[int] = set()

    @property
    def max_history(self) -> int:
        return self._max_history

    @property
    def defaults(self) -> UserSettings:
        return self._defaults

    @property
    def storage(self) -> SessionStorage | None:
        return self._storage

    def _fresh(self) -> UserSettings:
        return UserSettings(
            model=self._defaults.model,
            system=self._defaults.system,
            reasoning_effort=self._defaults.reasoning_effort,
            verbosity=self._defaults.verbosity,
            max_tokens=self._defaults.max_tokens,
            compression_on=self._defaults.compression_on,
            keep_recent=self._defaults.keep_recent,
        )

    def get(self, chat_id: int) -> Session:
        session = self._sessions.get(chat_id)
        if session is None:
            session = Session(settings=self._fresh(), defaults=self._defaults)
            self._sessions[chat_id] = session
        return session

    async def ensure_loaded(self, chat_id: int) -> Session:
        """Вернуть сессию, при первом обращении подняв её с диска.

        Один раз на пользователя: дальше источник правды — память, а на диск
        пишем после каждого изменения (`save`/`forget`).
        """
        if chat_id in self._loaded:
            return self.get(chat_id)
        self._loaded.add(chat_id)
        session = self.get(chat_id)
        if self._storage is None or not self._storage.enabled:
            return session
        raw = await self._storage.load(chat_id)
        if raw is None:
            return session
        restored = restore(raw, self._defaults, self._max_history)
        if restored is None:
            logger.warning("сессия %s в базе нечитаема, начинаем заново", chat_id)
            return session
        session.settings = restored.settings
        session.history = restored.history
        session.compression.summary = restored.summary
        return session

    async def save(self, chat_id: int, session: Session) -> None:
        if self._storage is None or not self._storage.enabled:
            return
        payload = dump(session.settings, session.history, session.compression)
        await self._storage.save(chat_id, payload)

    async def forget(self, chat_id: int, session: Session) -> None:
        """История стёрта — убрать с диска, но настройки оставить."""
        await self.save(chat_id, session)
