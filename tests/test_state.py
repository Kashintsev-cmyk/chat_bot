"""Сессии пользователей и обрезка истории."""

from __future__ import annotations

from chat_bot.messages import Message
from chat_bot.models import MODEL_IDS
from chat_bot.settings import UserSettings
from chat_bot.state import SessionStore, trim


def _defaults(model: str = MODEL_IDS[1]) -> UserSettings:
    return UserSettings(model=model)


def _msgs(n: int) -> list[Message]:
    return [Message(role="user", content=str(i)) for i in range(n)]


def test_trim_keeps_last_messages() -> None:
    result = trim(_msgs(5), 2)
    assert [m.content for m in result] == ["3", "4"]


def test_trim_noop_when_short() -> None:
    history = _msgs(2)
    assert trim(history, 5) is history


def test_trim_rejects_zero() -> None:
    try:
        trim(_msgs(1), 0)
    except ValueError:
        return
    raise AssertionError("ожидалась ValueError")


def test_store_creates_session_from_defaults() -> None:
    store = SessionStore(defaults=_defaults(MODEL_IDS[1]), max_history=10)
    session = store.get(42)
    assert session.settings.model == MODEL_IDS[1]
    assert session.history == []


def test_store_returns_same_session_per_user() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    assert store.get(1) is store.get(1)
    assert store.get(1) is not store.get(2)


def test_sessions_are_isolated() -> None:
    store = SessionStore(defaults=_defaults(MODEL_IDS[0]), max_history=10)
    store.get(1).settings.model = MODEL_IDS[2]
    assert store.get(2).settings.model == MODEL_IDS[0]


def test_settings_copy_not_shared_with_defaults() -> None:
    defaults = _defaults(MODEL_IDS[0])
    store = SessionStore(defaults=defaults, max_history=10)
    store.get(1).settings.max_tokens = 1024
    assert defaults.max_tokens == 4096


def test_add_respects_max_history() -> None:
    store = SessionStore(defaults=_defaults(), max_history=3)
    session = store.get(1)
    for i in range(5):
        session.add("user", str(i), store.max_history)
    assert [m.content for m in session.history] == ["2", "3", "4"]


def test_reset_history_keeps_settings() -> None:
    store = SessionStore(defaults=_defaults(), max_history=3)
    session = store.get(1)
    session.settings.model = MODEL_IDS[2]
    session.add("user", "hi", store.max_history)
    session.reset_history()
    assert session.history == []
    assert session.settings.model == MODEL_IDS[2]


def test_reset_settings_restores_defaults() -> None:
    store = SessionStore(defaults=_defaults(MODEL_IDS[0]), max_history=3)
    session = store.get(1)
    session.settings.model = MODEL_IDS[2]
    session.settings.system = "будь краток"
    session.reset_settings()
    assert session.settings.model == MODEL_IDS[0]
    assert session.settings.system == ""
