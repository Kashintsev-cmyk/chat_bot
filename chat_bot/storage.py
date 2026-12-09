"""Сохранение сессий на диск (SQLite), чтобы рестарт не стирал историю.

Зачем: `state.SessionStore` держит сессии в памяти процесса. При деплое
(`pkill -9 -f "python -m chat_bot"`, `systemctl restart`) история диалога и
сводка компрессии исчезали — пользователь возвращался в пустую сессию.

Что храним: настройки, историю (роль + текст), сводку компрессии и замеры
usage предыдущего запроса (`last_input_tokens`/`last_estimate_tokens`) —
по ним триггер сжатия считает реальный размер контекста, а не эвристику.
Чего НЕ храним: base64-картинки. Одно фото — мегабайты, а в истории они
живут только до перезапуска (см. `messages.MAX_IMAGE_MESSAGES`). После
рестарта у сообщения остаётся текст с пометкой о приложенном изображении.

Песочница systemd: unit запускается с `ProtectSystem=strict`, поэтому из
коробки писать некуда. Если открыть файл не удалось — модуль НЕ падает и
не мешает боту: один warning в лог, дальше работаем как раньше, в памяти.
Поэтому персист включается не кодом, а строкой `StateDirectory=` в unit
(см. `deploy/chat-bot.service`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from chat_bot.compression import CompressionState
from chat_bot.messages import Message
from chat_bot.models import canonical_model_id, get_model
from chat_bot.settings import UserSettings

if TYPE_CHECKING:
    from chat_bot.state import ChatSessions

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 2
SESSION_SCHEMA_VERSION = 2
CHAT_SCHEMA_VERSION = 3

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS sessions (
    chat_id    INTEGER PRIMARY KEY,
    updated_at TEXT NOT NULL,
    payload    TEXT NOT NULL
)
"""


def dump_chat(chat: ChatSessions) -> str:
    """Сериализовать все сессии чата и ID активной сессии."""
    payload = {
        "v": CHAT_SCHEMA_VERSION,
        "active_id": chat.active_id,
        "sessions": [
            {
                "id": item.id,
                "name": item.name,
                "data": json.loads(
                    dump(
                        item.session.settings,
                        item.session.history,
                        item.session.compression,
                        item.session.last_input_tokens,
                        item.session.last_estimate_tokens,
                        item.session.total_input_tokens,
                        item.session.total_output_tokens,
                        item.session.total_reasoning_tokens,
                        item.session.total_cache_read_tokens,
                        item.session.total_cost_rub,
                    )
                ),
            }
            for item in chat.sessions
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


def restore_chat(
    raw: str, defaults: UserSettings, max_history: int
) -> ChatSessions | None:
    """Восстановить v3-набор или преобразовать прежний payload одной сессии."""
    from chat_bot.state import (
        FIRST_SESSION_NAME,
        ChatSessions,
        NamedSession,
        Session,
        auto_session_name,
        clean_session_name,
    )

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None

    if payload.get("v") == SCHEMA_VERSION:
        restored = restore(raw, defaults, max_history)
        if restored is None:
            return None
        item = NamedSession(
            id="legacy",
            name=FIRST_SESSION_NAME,
            session=Session(settings=restored.settings, defaults=defaults),
        )
        item.session.history = restored.history
        item.session.compression.summary = restored.summary
        item.session.last_input_tokens = restored.last_input_tokens
        item.session.last_estimate_tokens = restored.last_estimate_tokens
        item.session.total_input_tokens = restored.total_input_tokens
        item.session.total_output_tokens = restored.total_output_tokens
        item.session.total_reasoning_tokens = restored.total_reasoning_tokens
        item.session.total_cache_read_tokens = restored.total_cache_read_tokens
        item.session.total_cost_rub = restored.total_cost_rub
        return ChatSessions([item], item.id)

    if payload.get("v") != CHAT_SCHEMA_VERSION or not isinstance(
        payload.get("sessions"), list
    ):
        return None
    items: list[NamedSession] = []
    for entry in payload["sessions"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("data"), dict):
            continue
        encoded = json.dumps(entry["data"], ensure_ascii=False)
        restored = restore(encoded, defaults, max_history)
        if restored is None:
            continue
        session = Session(settings=restored.settings, defaults=defaults)
        session.history = restored.history
        session.compression.summary = restored.summary
        session.last_input_tokens = restored.last_input_tokens
        session.last_estimate_tokens = restored.last_estimate_tokens
        session.total_input_tokens = restored.total_input_tokens
        session.total_output_tokens = restored.total_output_tokens
        session.total_reasoning_tokens = restored.total_reasoning_tokens
        session.total_cache_read_tokens = restored.total_cache_read_tokens
        session.total_cost_rub = restored.total_cost_rub
        session_id = entry.get("id")
        name = entry.get("name")
        items.append(
            NamedSession(
                id=session_id if isinstance(session_id, str) else secrets.token_hex(4),
                name=clean_session_name(name if isinstance(name, str) else None)
                or auto_session_name(items),
                session=session,
            )
        )
    if not items:
        return None
    active_id = payload.get("active_id")
    if not isinstance(active_id, str) or not any(
        item.id == active_id for item in items
    ):
        active_id = items[0].id
    return ChatSessions(items, active_id)


@dataclass(frozen=True)
class RestoredSession:
    """То, что удалось прочитать из базы (не все поля сессии)."""

    settings: UserSettings
    history: list[Message]
    summary: str
    # Замеры прошлого запроса: без них после рестарта триггер сжатия падает
    # на эвристику len/3 и недооценивает контекст в 2-3 раза (см. compression).
    last_input_tokens: int = 0
    last_estimate_tokens: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_reasoning_tokens: int = 0
    total_cache_read_tokens: int = 0
    total_cost_rub: float = 0.0


def dump(
    settings: UserSettings,
    history: list[Message],
    compression: CompressionState,
    last_input_tokens: int = 0,
    last_estimate_tokens: int = 0,
    total_input_tokens: int = 0,
    total_output_tokens: int = 0,
    total_reasoning_tokens: int = 0,
    total_cache_read_tokens: int = 0,
    total_cost_rub: float = 0.0,
) -> str:
    """Сериализовать сессию в JSON. Картинки отбрасываются — см. docstring модуля."""
    payload: dict[str, Any] = {
        "v": SESSION_SCHEMA_VERSION,
        "settings": {
            "model": settings.model,
            "system": settings.system,
            "reasoning_effort": settings.reasoning_effort,
            "verbosity": settings.verbosity,
            "max_tokens": settings.max_tokens,
            "compression_on": settings.compression_on,
            "web_search": settings.web_search,
            "show_reasoning": settings.show_reasoning,
        },
        "summary": compression.summary,
        # usage основного запроса: переживает рестарт, чтобы триггер сжатия
        # не пересчитывался от чистой эвристики (как в agent-coder).
        "last_input_tokens": last_input_tokens,
        "last_estimate_tokens": last_estimate_tokens,
        "total_input_tokens": total_input_tokens,
        "total_output_tokens": total_output_tokens,
        "total_reasoning_tokens": total_reasoning_tokens,
        "total_cache_read_tokens": total_cache_read_tokens,
        "total_cost_rub": total_cost_rub,
        "history": [
            {"role": m.role, "content": m.content, "created_at": m.created_at}
            for m in history
            if m.content or m.images
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


def _restore_history(raw: list[Any]) -> list[Message]:
    """Восстановить историю. Картинок в базе нет — только роль и текст."""
    restored: list[Message] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        created_at = item.get("created_at")
        restored.append(
            Message(
                role=role,
                content=content,
                created_at=created_at if isinstance(created_at, str) else None,
            )
        )
    return restored


def restore(
    raw: str, defaults: UserSettings, max_history: int
) -> RestoredSession | None:
    """Разобрать JSON из базы. None — формат чужой/битый, берём дефолты."""
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict) or payload.get("v") != SCHEMA_VERSION:
        return None

    raw_settings = payload.get("settings")
    if not isinstance(raw_settings, dict):
        return None

    settings = UserSettings(
        model=defaults.model,
        system=defaults.system,
        reasoning_effort=defaults.reasoning_effort,
        verbosity=defaults.verbosity,
        max_tokens=defaults.max_tokens,
        compression_on=defaults.compression_on,
    )
    # Модель могла исчезнуть из реестра между версиями — тогда оставляем дефолт.
    model = raw_settings.get("model")
    if isinstance(model, str):
        model = canonical_model_id(model)
        if get_model(model) is not None:
            settings.model = model
    system = raw_settings.get("system")
    if isinstance(system, str):
        settings.system = system
    for name in ("reasoning_effort", "verbosity"):
        value = raw_settings.get(name)
        if isinstance(value, str):
            setattr(settings, name, value)
    # Старое max_tokens в сохранённой сессии игнорируем: лимит теперь общий,
    # задаётся оператором через MAX_TOKENS и применяется ко всем клиентам.
    if isinstance(raw_settings.get("compression_on"), bool):
        settings.compression_on = raw_settings["compression_on"]
    if isinstance(raw_settings.get("web_search"), bool):
        settings.web_search = raw_settings["web_search"]
    if isinstance(raw_settings.get("show_reasoning"), bool):
        settings.show_reasoning = raw_settings["show_reasoning"]

    # Восстановление сессии должно учитывать API-лимит модели, если каталог
    # уже загружен; иначе используем статический fallback.
    from chat_bot.model_catalog import catalog

    info = catalog.get(settings.model) or get_model(settings.model)
    if info is not None:
        settings.clamp_to_model(info)

    raw_history = payload.get("history")
    history = _restore_history(raw_history) if isinstance(raw_history, list) else []
    if max_history > 0 and len(history) > max_history:
        history = history[-max_history:]

    summary = payload.get("summary")
    last_input = payload.get("last_input_tokens")
    last_estimate = payload.get("last_estimate_tokens")
    return RestoredSession(
        settings=settings,
        history=history,
        summary=summary if isinstance(summary, str) else "",
        last_input_tokens=_non_negative_int(last_input),
        last_estimate_tokens=_non_negative_int(last_estimate),
        total_input_tokens=_non_negative_int(payload.get("total_input_tokens")),
        total_output_tokens=_non_negative_int(payload.get("total_output_tokens")),
        total_reasoning_tokens=_non_negative_int(
            payload.get("total_reasoning_tokens")
        ),
        total_cache_read_tokens=_non_negative_int(
            payload.get("total_cache_read_tokens")
        ),
        total_cost_rub=_non_negative_float(payload.get("total_cost_rub")),
    )


def _non_negative_float(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return max(0.0, float(value))


def _non_negative_int(value: Any) -> int:
    """Целое >= 0 из payload; bool и мусор — 0."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


class SessionStorage:
    """Файл SQLite с сессиями. Недоступный путь — не ошибка, а режим «без диска».

    `path=None` — персист отключён. Недоступный путь (нет прав, нет каталога)
    логируется один раз и переводит объект в тот же режим: `enabled` = False.
    """

    def __init__(self, path: Path | None) -> None:
        self._path = path
        self._enabled = path is not None
        self._broken = False

    @property
    def path(self) -> Path | None:
        return self._path

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _disable(self, exc: Exception) -> None:
        if self._broken:
            return
        self._broken = True
        self._enabled = False
        logger.warning(
            "persist отключён: не удалось открыть %s (%s). "
            "Скорее всего в unit нет StateDirectory=/ReadWritePaths= — "
            "бот продолжит работать в памяти.",
            self._path,
            exc,
        )

    def _connect(self) -> sqlite3.Connection:
        assert self._path is not None
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._path, timeout=5)
        conn.execute(_CREATE_TABLE)
        self._migrate_schema(conn)
        conn.commit()
        return conn

    @staticmethod
    def _migrate_schema(conn: sqlite3.Connection) -> None:
        """v1 (user_id) → v2 (chat_id). Идемпотентна (повторный вызов — no-op).

        Миграция существующих данных: личка = chat_id == user_id, поэтому
        переименование колонки достаточно. В группах раньше сессии были
        привязаны к user_id автора — после миграции каждый «автор» получит
        chat_id, равный user_id; это фантомные записи, которые никогда не
        прочитаются (в группе chat_id != user_id), но и не мешают.
        """
        cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
        if "user_id" in cols and "chat_id" not in cols:
            conn.execute("ALTER TABLE sessions RENAME COLUMN user_id TO chat_id")
            logger.info("миграция схемы sessions: user_id → chat_id (v1→v2)")

    def prepare(self) -> bool:
        """Проверить, что писать есть куда, ещё до первого хода пользователя.

        Ленивая проверка (при первом `save`) выглядит хуже: warning прилетал бы
        посреди диалога, а лог старта врал бы про включённый персист. Здесь та же
        деградация, только сразу и один раз.
        """
        if not self._enabled:
            return False
        try:
            self._connect().close()
        except (sqlite3.Error, OSError) as exc:
            self._disable(exc)
            return False
        return True

    def _load_sync(self, chat_id: int) -> str | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT payload FROM sessions WHERE chat_id = ?", (chat_id,)
            ).fetchone()
        finally:
            conn.close()
        return row[0] if row else None

    def _save_sync(self, chat_id: int, payload: str) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO sessions (chat_id, updated_at, payload) VALUES (?, ?, ?) "
                "ON CONFLICT(chat_id) DO UPDATE SET "
                "updated_at = excluded.updated_at, payload = excluded.payload",
                (chat_id, datetime.now(UTC).isoformat(timespec="seconds"), payload),
            )
            conn.commit()
        finally:
            conn.close()

    async def load(self, chat_id: int) -> str | None:
        if not self._enabled:
            return None
        try:
            return await asyncio.to_thread(self._load_sync, chat_id)
        except (sqlite3.Error, OSError) as exc:
            self._disable(exc)
            return None

    async def save(self, chat_id: int, payload: str) -> None:
        if not self._enabled:
            return
        try:
            await asyncio.to_thread(self._save_sync, chat_id, payload)
        except (sqlite3.Error, OSError) as exc:
            self._disable(exc)

    async def forget(self, chat_id: int) -> None:
        if not self._enabled:
            return
        try:
            await asyncio.to_thread(self._forget_sync, chat_id)
        except (sqlite3.Error, OSError) as exc:
            self._disable(exc)

    def _forget_sync(self, chat_id: int) -> None:
        conn = self._connect()
        try:
            conn.execute("DELETE FROM sessions WHERE chat_id = ?", (chat_id,))
            conn.commit()
        finally:
            conn.close()
