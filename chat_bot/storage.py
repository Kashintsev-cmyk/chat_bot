"""Сохранение сессий на диск (SQLite), чтобы рестарт не стирал историю.

Зачем: `state.SessionStore` держит сессии в памяти процесса. При деплое
(`pkill -9 -f "python -m chat_bot"`, `systemctl restart`) история диалога и
сводка компрессии исчезали — пользователь возвращался в пустую сессию.

Что храним: настройки, историю (роль + текст), сводку компрессии.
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
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from chat_bot.compression import CompressionState
from chat_bot.messages import Message
from chat_bot.models import get_model
from chat_bot.settings import UserSettings

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS sessions (
    user_id    INTEGER PRIMARY KEY,
    updated_at TEXT NOT NULL,
    payload    TEXT NOT NULL
)
"""


@dataclass(frozen=True)
class RestoredSession:
    """То, что удалось прочитать из базы (не все поля сессии)."""

    settings: UserSettings
    history: list[Message]
    summary: str


def dump(
    settings: UserSettings, history: list[Message], compression: CompressionState
) -> str:
    """Сериализовать сессию в JSON. Картинки отбрасываются — см. docstring модуля."""
    payload: dict[str, Any] = {
        "v": SCHEMA_VERSION,
        "settings": {
            "model": settings.model,
            "system": settings.system,
            "reasoning_effort": settings.reasoning_effort,
            "verbosity": settings.verbosity,
            "max_tokens": settings.max_tokens,
            "compression_on": settings.compression_on,
            "keep_recent": settings.keep_recent,
        },
        "summary": compression.summary,
        "history": [
            {"role": m.role, "content": m.content}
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
        restored.append(Message(role=role, content=content))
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
        keep_recent=defaults.keep_recent,
    )
    # Модель могла исчезнуть из реестра между версиями — тогда оставляем дефолт.
    model = raw_settings.get("model")
    if isinstance(model, str) and get_model(model) is not None:
        settings.model = model
    system = raw_settings.get("system")
    if isinstance(system, str):
        settings.system = system
    for name in ("reasoning_effort", "verbosity"):
        value = raw_settings.get(name)
        if isinstance(value, str):
            setattr(settings, name, value)
    for name in ("max_tokens", "keep_recent"):
        value = raw_settings.get(name)
        if isinstance(value, int) and not isinstance(value, bool):
            setattr(settings, name, value)
    if isinstance(raw_settings.get("compression_on"), bool):
        settings.compression_on = raw_settings["compression_on"]

    info = get_model(settings.model)
    if info is not None:
        settings.clamp_to_model(info)

    raw_history = payload.get("history")
    history = _restore_history(raw_history) if isinstance(raw_history, list) else []
    if len(history) > max_history:
        history = history[-max_history:]

    summary = payload.get("summary")
    return RestoredSession(
        settings=settings,
        history=history,
        summary=summary if isinstance(summary, str) else "",
    )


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
        conn.commit()
        return conn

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

    def _load_sync(self, user_id: int) -> str | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT payload FROM sessions WHERE user_id = ?", (user_id,)
            ).fetchone()
        finally:
            conn.close()
        return row[0] if row else None

    def _save_sync(self, user_id: int, payload: str) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO sessions (user_id, updated_at, payload) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET "
                "updated_at = excluded.updated_at, payload = excluded.payload",
                (user_id, datetime.now(UTC).isoformat(timespec="seconds"), payload),
            )
            conn.commit()
        finally:
            conn.close()

    async def load(self, user_id: int) -> str | None:
        if not self._enabled:
            return None
        try:
            return await asyncio.to_thread(self._load_sync, user_id)
        except (sqlite3.Error, OSError) as exc:
            self._disable(exc)
            return None

    async def save(self, user_id: int, payload: str) -> None:
        if not self._enabled:
            return
        try:
            await asyncio.to_thread(self._save_sync, user_id, payload)
        except (sqlite3.Error, OSError) as exc:
            self._disable(exc)

    async def forget(self, user_id: int) -> None:
        if not self._enabled:
            return
        try:
            await asyncio.to_thread(self._forget_sync, user_id)
        except (sqlite3.Error, OSError) as exc:
            self._disable(exc)

    def _forget_sync(self, user_id: int) -> None:
        conn = self._connect()
        try:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            conn.commit()
        finally:
            conn.close()
