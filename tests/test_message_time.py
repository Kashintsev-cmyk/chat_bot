"""Время сообщений: created_at сохраняется, старые записи загружаются без него."""

from __future__ import annotations

import json

from chat_bot.compression import CompressionState
from chat_bot.messages import Message
from chat_bot.models import MODEL_IDS
from chat_bot.settings import UserSettings
from chat_bot.storage import dump, restore


def _settings() -> UserSettings:
    return UserSettings(model=MODEL_IDS[1])


def test_created_at_defaults_to_none() -> None:
    assert Message(role="user", content="привет").created_at is None


def test_dump_restore_keeps_created_at() -> None:
    stamp = "2026-11-16T10:00:00+00:00"
    history = [Message(role="user", content="привет", created_at=stamp)]
    raw = dump(_settings(), history, CompressionState())

    restored = restore(raw, _settings(), 40)

    assert restored is not None
    assert restored.history[0].created_at == stamp


def test_legacy_record_without_created_at_restores_as_none() -> None:
    data = json.loads(dump(_settings(), [], CompressionState()))
    data["history"] = [{"role": "assistant", "content": "старый ответ"}]

    restored = restore(json.dumps(data, ensure_ascii=False), _settings(), 40)

    assert restored is not None
    assert restored.history[0].content == "старый ответ"
    assert restored.history[0].created_at is None


def test_non_string_created_at_is_ignored() -> None:
    data = json.loads(dump(_settings(), [], CompressionState()))
    data["history"] = [{"role": "user", "content": "x", "created_at": 123}]

    restored = restore(json.dumps(data, ensure_ascii=False), _settings(), 40)

    assert restored is not None
    assert restored.history[0].created_at is None
