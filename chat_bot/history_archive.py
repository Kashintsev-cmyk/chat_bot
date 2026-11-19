"""Архив сжатой истории сессий (RAG-lite).

Зачем: `compression.compress()` выбрасывает старую часть диалога безвозвратно —
она заменяется сводкой. Сводка неизбежно теряет детали (номера, пути, имена),
и «а что мы решили в прошлый раз?» уже не восстановить. Поэтому при сжатии
выброшенные сообщения дописываются в
`<каталог SESSION_DB>/archive/<chat_id>-<session_id>.jsonl` — одна строка
JSON на сообщение, файл только дописывается.

Аналог: `agent_coder/agent/history_archive.py` (там есть инструмент
`search_history`, который ищет по архиву через ripgrep; в чат-боте инструментов
нет, поэтому архив — просто страховка и материал для разбора инцидентов).

Архив включается вместе с персистом: каталог выводится из `SESSION_DB`.
Пустой `SESSION_DB` (или неписабельный каталог) — архив молча выключен:
сжатие от этого работать не перестаёт, поэтому здесь только warning в лог.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ARCHIVE_SUBDIR = "archive"


def archive_dir(session_db: str) -> Path | None:
    """Каталог архива рядом с базой сессий. None — персист не настроен."""
    raw = (session_db or "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().parent / ARCHIVE_SUBDIR


def archive_path(directory: Path | None, chat_id: int, session_id: str) -> Path | None:
    """Путь к архиву конкретной сессии.

    id сессии — `secrets.token_hex(4)` (только hex), но чистим от разделителей
    всё равно: id приходит из payload базы, а его формат нам не гарантирован.
    """
    if directory is None:
        return None
    safe = "".join(ch for ch in session_id if ch.isalnum() or ch in "-_")
    if not safe:
        safe = "unknown"
    return directory / f"{int(chat_id)}-{safe}.jsonl"


def append_messages(path: Path | None, messages: list[dict[str, Any]]) -> int:
    """Дописать сообщения в архив. Возвращает число записанных (0 — не вышло).

    Ошибки ввода-вывода не пробрасываем: сжатие уже прошло, терять из-за
    архива рабочий ход пользователя нельзя.
    """
    if path is None or not messages:
        return 0
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            for message in messages:
                f.write(json.dumps(message, ensure_ascii=False) + "\n")
        return len(messages)
    except OSError as exc:
        logger.warning("history_archive.append failed for %s: %s", path, exc)
        return 0


def load(path: Path | None) -> list[dict[str, Any]]:
    """Прочитать весь архив (для отладки и тестов)."""
    if path is None or not path.exists():
        return []
    messages: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    messages.append(item)
    except OSError as exc:
        logger.warning("history_archive.load failed for %s: %s", path, exc)
    return messages


def delete(path: Path | None) -> bool:
    """Удалить архив сессии (сессию удалили или начали заново)."""
    if path is None:
        return False
    try:
        if path.exists():
            path.unlink()
            return True
    except OSError as exc:
        logger.warning("history_archive.delete failed for %s: %s", path, exc)
    return False
