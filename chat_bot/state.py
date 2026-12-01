"""Сессии пользователей: настройки, история диалога, состояние сжатия."""

from __future__ import annotations

import asyncio
import logging
import secrets
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from chat_bot.compression import CompressionState
from chat_bot.messages import MAX_FILE_MESSAGES, MAX_IMAGE_MESSAGES, Message, Role
from chat_bot.settings import UserSettings
from chat_bot.storage import SessionStorage, dump_chat, restore_chat

logger = logging.getLogger(__name__)

# Имя сессии видно только на кнопке в списке — 40 символов хватает с запасом,
# а в callback_data имя не попадает (там короткий id), поэтому лимит не связан
# с 64-байтным ограничением Telegram.
SESSION_NAME_MAX_LEN = 40
FIRST_SESSION_NAME = "Основная"

# Результаты SessionStore.delete: бот показывает разный текст на каждый случай.
DELETE_OK = "ok"
DELETE_NOT_FOUND = "not_found"
DELETE_LAST = "last"


def clean_session_name(name: str | None) -> str:
    """Привести имя к пригодному виду: без крайних пробелов, не длиннее лимита."""
    return (name or "").strip()[:SESSION_NAME_MAX_LEN].strip()


def auto_session_name(sessions: list[NamedSession]) -> str:
    """Следующее свободное имя вида «Сессия N» — по количеству уже созданных.

    Проверка на занятость нужна потому, что пользователь может переименовать
    сессию в «Сессия 3» вручную, и тогда нумерация по len() дала бы дубль.
    """
    used = {item.name for item in sessions}
    number = len(sessions) + 1
    while f"Сессия {number}" in used:
        number += 1
    return f"Сессия {number}"


@dataclass
class Session:
    settings: UserSettings
    defaults: UserSettings
    history: list[Message] = field(default_factory=list)
    compression: CompressionState = field(default_factory=CompressionState)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Ожидаемый следующий текст от пользователя (например, system prompt).
    pending_input: str | None = None
    # Какую сессию переименовываем, пока ждём ввод имени (None — активную).
    pending_session_id: str | None = None
    # prompt_tokens последнего запроса; cache_read входит в это значение
    # и не должен прибавляться повторно. Используется триггером компрессии.
    last_input_tokens: int = 0
    # Эвристическая оценка тех же messages, что дали last_input_tokens.
    # Отношение этих двух даёт коэффициент пересчёта эвристики в реальность.
    last_estimate_tokens: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read_tokens: int = 0
    total_cost_rub: float = 0.0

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
                created_at=datetime.now(UTC).isoformat(timespec="seconds"),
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
    """Оставить последние max_history сообщений; 0 означает без лимита."""
    if max_history < 0:
        raise ValueError("max_history должен быть >= 0")
    if max_history == 0 or len(history) <= max_history:
        return history
    return history[-max_history:]


@dataclass
class NamedSession:
    id: str
    name: str
    session: Session


@dataclass
class ChatSessions:
    sessions: list[NamedSession]
    active_id: str

    @property
    def active(self) -> Session:
        for item in self.sessions:
            if item.id == self.active_id:
                return item.session
        raise RuntimeError("активная сессия отсутствует")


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
        self._chats: dict[int, ChatSessions] = {}
        self._loaded: set[int] = set()
        self._load_locks: dict[int, asyncio.Lock] = {}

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
            web_search=self._defaults.web_search,
            show_reasoning=self._defaults.show_reasoning,
        )

    def _new_session(self, settings: UserSettings | None = None) -> Session:
        return Session(
            settings=settings or self._fresh(),
            defaults=self._defaults,
        )

    def _chat(self, chat_id: int) -> ChatSessions:
        if chat_id not in self._chats:
            session = self._new_session()
            item = NamedSession(
                id=secrets.token_hex(4), name=FIRST_SESSION_NAME, session=session
            )
            self._chats[chat_id] = ChatSessions([item], item.id)
        return self._chats[chat_id]

    def get(self, chat_id: int) -> Session:
        return self._chat(chat_id).active

    def list_sessions(self, chat_id: int) -> list[NamedSession]:
        return list(self._chat(chat_id).sessions)

    def create(self, chat_id: int, name: str | None = None) -> Session:
        chat = self._chat(chat_id)
        settings = self.get(chat_id).settings
        item = NamedSession(
            id=secrets.token_hex(4),
            name=clean_session_name(name) or auto_session_name(chat.sessions),
            session=self._new_session(replace(settings)),
        )
        chat.sessions.append(item)
        chat.active_id = item.id
        return item.session

    def select(self, chat_id: int, session_id: str) -> Session | None:
        chat = self._chat(chat_id)
        for item in chat.sessions:
            if item.id == session_id:
                chat.active_id = item.id
                return item.session
        return None

    def active_name(self, chat_id: int) -> str:
        chat = self._chat(chat_id)
        return next(item.name for item in chat.sessions if item.id == chat.active_id)

    def rename(self, chat_id: int, session_id: str, name: str) -> bool:
        """Переименовать сессию. Пустое имя — отказ (иначе кнопка станет невидимой).

        Возвращает False, если сессии с таким id нет: вызывающий показывает
        алерт, а не молча меняет не то.
        """
        new_name = clean_session_name(name)
        if not new_name:
            return False
        for item in self._chat(chat_id).sessions:
            if item.id == session_id:
                item.name = new_name
                return True
        return False

    def rename_active(self, chat_id: int, name: str) -> bool:
        return self.rename(chat_id, self._chat(chat_id).active_id, name)

    def session_name(self, chat_id: int, session_id: str) -> str | None:
        """Имя сессии по id — для экрана переименования и проверок."""
        for item in self._chat(chat_id).sessions:
            if item.id == session_id:
                return item.name
        return None

    def count(self, chat_id: int) -> int:
        return len(self._chat(chat_id).sessions)

    def active_id(self, chat_id: int) -> str:
        return self._chat(chat_id).active_id

    def history_len(self, chat_id: int, session_id: str) -> int:
        """Размер истории сессии — для предупреждения перед удалением."""
        for item in self._chat(chat_id).sessions:
            if item.id == session_id:
                return len(item.session.history)
        return 0

    def delete(self, chat_id: int, session_id: str) -> str:
        """Удалить сессию по id.

        Последнюю не удаляем: чат остался бы без сессий, а `ChatSessions.active`
        рассчитан хотя бы на одну. Возвращает код — вызывающий показывает
        разный текст на «нет такой» и «последняя».
        """
        chat = self._chat(chat_id)
        target = next((item for item in chat.sessions if item.id == session_id), None)
        if target is None:
            return DELETE_NOT_FOUND
        if len(chat.sessions) < 2:
            return DELETE_LAST
        chat.sessions = [item for item in chat.sessions if item.id != session_id]
        if chat.active_id == session_id:
            # Активной становится первая оставшаяся — предсказуемо и без
            # случайного «перескока» на последнюю.
            chat.active_id = chat.sessions[0].id
        return DELETE_OK

    async def ensure_loaded(self, chat_id: int) -> Session:
        """Восстановить набор сессий чата с диска при первом обращении."""
        lock = self._load_locks.setdefault(chat_id, asyncio.Lock())
        async with lock:
            if chat_id in self._loaded:
                return self.get(chat_id)

            session = self.get(chat_id)
            if self._storage is None or not self._storage.enabled:
                self._loaded.add(chat_id)
                return session

            raw = await self._storage.load(chat_id)
            if raw is None:
                self._loaded.add(chat_id)
                return session

            restored = restore_chat(raw, self._defaults, self._max_history)
            if restored is None:
                logger.warning(
                    "сессии чата %s в базе нечитаемы, начинаем заново", chat_id
                )
                self._loaded.add(chat_id)
                return session

            self._chats[chat_id] = restored
            self._loaded.add(chat_id)
            return restored.active

    async def save(self, chat_id: int, session: Session) -> None:
        if self._storage is None or not self._storage.enabled:
            return
        chat = self._chat(chat_id)
        payload = dump_chat(chat)
        await self._storage.save(chat_id, payload)

    async def forget(self, chat_id: int, session: Session) -> None:
        """Совместимость: сохранить состояние после очистки истории."""
        await self.save(chat_id, session)
