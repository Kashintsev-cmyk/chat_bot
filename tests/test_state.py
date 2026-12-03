"""Сессии пользователей и обрезка истории."""

from __future__ import annotations

from chat_bot.messages import Message
from chat_bot.models import MODEL_IDS
from chat_bot.settings import UserSettings
from chat_bot.state import (
    DELETE_LAST,
    DELETE_NOT_FOUND,
    DELETE_OK,
    FIRST_SESSION_NAME,
    SESSION_NAME_MAX_LEN,
    SessionStore,
    trim,
)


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


def test_trim_zero_keeps_all_messages() -> None:
    history = _msgs(5)
    assert trim(history, 0) is history


def test_trim_rejects_negative_limit() -> None:
    try:
        trim(_msgs(1), -1)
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
    store.get(1).add("user", "история первой темы", 10)
    first = store.get(1)
    second = store.create(1, "Вторая тема")
    second.add("user", "другая история", 10)
    assert store.get(1) is second
    assert store.select(1, store.list_sessions(1)[0].id) is first
    assert [m.content for m in store.get(1).history] == ["история первой темы"]
    assert store.select(1, store.list_sessions(1)[1].id) is second
    assert [m.content for m in store.get(1).history] == ["другая история"]
    assert store.get(1).settings.model == MODEL_IDS[2]


def test_settings_copy_not_shared_with_defaults() -> None:
    defaults = _defaults(MODEL_IDS[0])
    store = SessionStore(defaults=defaults, max_history=10)
    before = defaults.max_tokens
    store.get(1).settings.max_tokens = 1024
    assert defaults.max_tokens == before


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


# ---------- P1.3: ключ сессии по chat_id ----------


def test_session_key_by_chat_id() -> None:
    """Ключ — chat_id: в группе (chat=100) и личке (chat=user) разные сессии."""
    from chat_bot.settings import UserSettings
    from chat_bot.state import SessionStore

    defaults = UserSettings(model="anthropic/claude-haiku-5.5")
    store = SessionStore(defaults, max_history=10)

    # Один и тот же чат → одна и та же сессия
    a = store.get(100)
    b = store.get(100)
    assert a is b

    # Разные чаты → разные сессии
    c = store.get(101)
    assert c is not a


def test_storage_migration_v1_to_v2(tmp_path) -> None:
    """v1 (user_id) → v2 (chat_id): старые записи переживают миграцию.

    Личка: chat_id == user_id, поэтому существующие сессии читаются как раньше.
    Группа: старых записей не было; если бы были — они «фантомные» (chat_id
    группы != user_id автора), но не мешают.
    """
    import sqlite3

    from chat_bot.storage import SessionStorage

    db_path = tmp_path / "sessions.db"
    # Создать v1 схему вручную
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE sessions ("
        "user_id INTEGER PRIMARY KEY, "
        "updated_at TEXT NOT NULL, "
        "payload TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO sessions VALUES (123, '2026-11-16T00:00:00', '{\"v\":1}')"
    )
    conn.commit()
    conn.close()

    # Открыть через SessionStorage — миграция должна сработать.
    # Соединение ленивое: __init__ базу не трогает, миграция в _connect().
    storage = SessionStorage(db_path)
    assert storage.enabled
    assert storage.prepare() is True
    # Проверить колонку
    conn = sqlite3.connect(db_path)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
    conn.close()
    assert "chat_id" in cols
    assert "user_id" not in cols
    # Данные на месте
    conn = sqlite3.connect(db_path)
    rows = list(conn.execute("SELECT chat_id, payload FROM sessions"))
    conn.close()
    assert rows == [(123, '{"v":1}')]


def test_storage_migration_idempotent(tmp_path) -> None:
    """Повторное открытие v2-базы — no-op (не пытается снова RENAME)."""
    from chat_bot.storage import SessionStorage

    db_path = tmp_path / "sessions.db"
    assert SessionStorage(db_path).prepare()  # создаёт v2
    assert db_path.exists()
    # Второй раз — не должно упасть
    assert SessionStorage(db_path).prepare()


# ---------- имена сессий ----------


def test_first_session_named_by_constant() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    assert store.active_name(1) == FIRST_SESSION_NAME


def test_new_sessions_get_numbered_names() -> None:
    """Автоимя — «Сессия N» от числа сессий, а не безликое «Новая сессия»."""
    store = SessionStore(defaults=_defaults(), max_history=10)
    names = [store.active_name(1)]
    for _ in range(3):
        store.create(1)
        names.append(store.active_name(1))
    assert names == [FIRST_SESSION_NAME, "Сессия 2", "Сессия 3", "Сессия 4"]


def test_auto_name_skips_taken_numbers() -> None:
    """Ручное имя «Сессия 3» не должно приводить к дублю автоимени."""
    store = SessionStore(defaults=_defaults(), max_history=10)
    store.create(1, "Сессия 3")
    store.create(1)
    assert store.active_name(1) == "Сессия 4"
    names = [item.name for item in store.list_sessions(1)]
    assert len(names) == len(set(names))


def test_explicit_name_wins_over_auto() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    store.create(1, "  Работа  ")
    assert store.active_name(1) == "Работа"


def test_rename_updates_name() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    assert store.rename_active(1, "Новая тема") is True
    assert store.active_name(1) == "Новая тема"


def test_rename_rejects_empty_and_unknown() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    assert store.rename_active(1, "   ") is False
    assert store.rename(1, "нет-такого-id", "имя") is False
    assert store.active_name(1) == FIRST_SESSION_NAME


def test_rename_trims_and_limits_length() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    long_name = "  " + "я" * 100 + "  "
    assert store.rename_active(1, long_name) is True
    assert store.active_name(1) == "я" * SESSION_NAME_MAX_LEN


def test_rename_targets_given_session_not_active() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    store.create(1)
    first, second = store.list_sessions(1)
    assert store.rename(1, first.id, "Старая") is True
    assert store.session_name(1, first.id) == "Старая"
    assert store.session_name(1, second.id) == "Сессия 2"
    assert store.active_name(1) == "Сессия 2"


def test_delete_removes_inactive_session() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    store.create(1)
    first, second = store.list_sessions(1)
    assert store.delete(1, first.id) == DELETE_OK
    assert store.count(1) == 1
    assert store.session_name(1, first.id) is None
    assert store.active_name(1) == second.name


def test_delete_active_switches_to_first_remaining() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    store.create(1)
    store.create(1)
    first, second, third = store.list_sessions(1)
    assert store.active_name(1) == third.name
    assert store.delete(1, third.id) == DELETE_OK
    # Активной становится первая оставшаяся, а не случайная последняя.
    assert store.active_name(1) == first.name
    assert store.count(1) == 2


def test_delete_refuses_last_session() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    only = store.list_sessions(1)[0]
    assert store.delete(1, only.id) == DELETE_LAST
    assert store.count(1) == 1


def test_delete_unknown_id() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    store.create(1)
    assert store.delete(1, "нет-такого-id") == DELETE_NOT_FOUND
    assert store.count(1) == 2


def test_delete_keeps_other_chats_untouched() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    store.create(1)
    store.create(2)
    first, _ = store.list_sessions(1)
    assert store.delete(1, first.id) == DELETE_OK
    assert store.count(1) == 1
    assert store.count(2) == 2


def test_history_len_reports_session_size() -> None:
    store = SessionStore(defaults=_defaults(), max_history=10)
    session = store.get(1)
    for msg in _msgs(3):
        session.add(msg.role, msg.content, store.max_history)
    session_id = store.active_id(1)
    assert store.history_len(1, session_id) == 3
    assert store.history_len(1, "нет-такого-id") == 0
