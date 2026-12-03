"""Сохранение сессий на диск: SQLite, деградация без диска, восстановление."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from chat_bot.compression import CompressionState
from chat_bot.messages import Message
from chat_bot.models import MODEL_IDS, get_model
from chat_bot.settings import UserSettings
from chat_bot.state import DELETE_OK, SessionStore
from chat_bot.storage import SCHEMA_VERSION, SessionStorage, dump, restore


def _settings(model: str = MODEL_IDS[1]) -> UserSettings:
    return UserSettings(model=model)


def _dump(
    settings: UserSettings | None = None,
    history: list[Message] | None = None,
    summary: str = "",
) -> str:
    state = CompressionState(summary=summary)
    return dump(settings or _settings(), history or [], state)


# --- dump / restore -------------------------------------------------------


def test_dump_keeps_settings_and_history() -> None:
    settings = _settings(MODEL_IDS[2])
    settings.system = "будь краток"
    raw = _dump(settings, [Message(role="user", content="привет")])
    restored = restore(raw, _settings(), 40)
    assert restored is not None
    assert restored.settings.model == MODEL_IDS[2]
    assert restored.settings.system == "будь краток"
    assert [(m.role, m.content) for m in restored.history] == [("user", "привет")]


def test_restore_with_zero_limit_keeps_full_history() -> None:
    history = [Message(role="user", content=f"message-{i}") for i in range(50)]

    restored = restore(_dump(history=history), _settings(), 0)

    assert restored is not None
    assert len(restored.history) == 50
    assert restored.history[0].content == "message-0"


def test_dump_drops_base64_images() -> None:
    history = [
        Message(role="user", content="что тут?", images=["data:image/png;base64,AAA"])
    ]
    restored = restore(_dump(history=history), _settings(), 40)
    assert restored is not None
    assert restored.history[0].images == []
    assert restored.history[0].content == "что тут?"


def test_dump_keeps_image_only_message_as_text() -> None:
    """Сообщение без текста, но с картинкой, не должно потеряться целиком."""
    history = [Message(role="user", content="", images=["data:image/png;base64,AAA"])]
    restored = restore(_dump(history=history), _settings(), 40)
    assert restored is not None
    assert len(restored.history) == 1


def test_dump_skips_empty_messages() -> None:
    history = [Message(role="user", content=""), Message(role="user", content="ок")]
    restored = restore(_dump(history=history), _settings(), 40)
    assert restored is not None
    assert [m.content for m in restored.history] == ["ок"]


def test_dump_roundtrips_compression_summary() -> None:
    restored = restore(_dump(summary="краткое резюме"), _settings(), 40)
    assert restored is not None
    assert restored.summary == "краткое резюме"


def test_dump_roundtrips_last_input_tokens() -> None:
    """usage прошлого запроса переживает рестарт — триггер не падает на эвристику."""
    state = CompressionState(summary="")
    raw = dump(_settings(), [], state, 56_000, 23_000)
    restored = restore(raw, _settings(), 40)
    assert restored is not None
    assert restored.last_input_tokens == 56_000
    assert restored.last_estimate_tokens == 23_000


def test_dump_defaults_last_tokens_to_zero() -> None:
    restored = restore(_dump(), _settings(), 40)
    assert restored is not None
    assert restored.last_input_tokens == 0
    assert restored.last_estimate_tokens == 0


def test_restore_ignores_broken_last_tokens() -> None:
    """Мусор и отрицательные значения не должны ломать восстановление."""
    raw = _dump().replace('"last_input_tokens": 0', '"last_input_tokens": -5')
    restored = restore(raw, _settings(), 40)
    assert restored is not None
    assert restored.last_input_tokens == 0


def test_restore_ignores_non_numeric_last_tokens() -> None:
    raw = _dump().replace(
        '"last_estimate_tokens": 0', '"last_estimate_tokens": "много"'
    )
    restored = restore(raw, _settings(), 40)
    assert restored is not None
    assert restored.last_estimate_tokens == 0


def test_restore_rejects_broken_json() -> None:
    assert restore("{не json", _settings(), 40) is None


def test_restore_rejects_foreign_schema_version() -> None:
    raw = _dump().replace(f'"v": {SCHEMA_VERSION}', '"v": 999')
    assert restore(raw, _settings(), 40) is None


def test_restore_rejects_settings_of_wrong_type() -> None:
    raw = _dump().replace('"settings": {', '"settings": ["oops", {')
    raw = raw.replace('"show_reasoning": false}', '"show_reasoning": false}]')
    assert restore(raw, _settings(), 40) is None


def test_restore_falls_back_to_default_model_when_unknown() -> None:
    raw = _dump().replace(f'"{MODEL_IDS[1]}"', '"gone-model"')
    restored = restore(raw, _settings(MODEL_IDS[0]), 40)
    assert restored is not None
    assert restored.settings.model == MODEL_IDS[0]


def test_restore_migrates_legacy_model_id() -> None:
    legacy_id = "openai/gpt-6.1-sol-pro"
    current_id = "openai/gpt-6.1-sol"
    raw = _dump(_settings(legacy_id))

    restored = restore(raw, _settings(), 40)

    assert restored is not None
    assert restored.settings.model == current_id


def test_restore_truncates_history_to_max_history() -> None:
    history = [Message(role="user", content=str(i)) for i in range(10)]
    restored = restore(_dump(history=history), _settings(), 3)
    assert restored is not None
    assert [m.content for m in restored.history] == ["7", "8", "9"]


def test_restore_ignores_non_string_fields() -> None:
    raw = _dump().replace('"system": ""', '"system": 42')
    restored = restore(raw, _settings(), 40)
    assert restored is not None
    assert restored.settings.system == ""


def test_restore_clamps_settings_to_model() -> None:
    info = get_model(MODEL_IDS[1])
    assert info is not None
    raw = _dump().replace('"max_tokens": 4096', '"max_tokens": 999999')
    restored = restore(raw, _settings(), 40)
    assert restored is not None
    assert restored.settings.max_tokens <= info.capabilities.max_output_tokens


# --- SessionStorage -------------------------------------------------------


def test_storage_disabled_without_path() -> None:
    assert SessionStorage(None).enabled is False


@pytest.mark.asyncio
async def test_storage_roundtrip(tmp_path: Path) -> None:
    storage = SessionStorage(tmp_path / "sessions.db")
    assert storage.enabled is True
    assert await storage.load(1) is None
    await storage.save(1, "payload")
    assert await storage.load(1) == "payload"
    await storage.save(1, "payload2")
    assert await storage.load(1) == "payload2"


@pytest.mark.asyncio
async def test_storage_survives_new_instance(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    await SessionStorage(path).save(7, "живёт на диске")
    assert await SessionStorage(path).load(7) == "живёт на диске"


@pytest.mark.asyncio
async def test_storage_forget_removes_row(tmp_path: Path) -> None:
    storage = SessionStorage(tmp_path / "sessions.db")
    await storage.save(3, "payload")
    await storage.forget(3)
    assert await storage.load(3) is None


@pytest.mark.asyncio
async def test_storage_disables_itself_on_bad_path(tmp_path: Path) -> None:
    """Каталог вместо файла — писать некуда, но бот продолжает работать."""
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    storage = SessionStorage(blocker / "sessions.db")
    assert storage.enabled is True
    await storage.save(1, "payload")
    assert storage.enabled is False
    assert await storage.load(1) is None


@pytest.mark.asyncio
async def test_storage_prepare_creates_file(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "dir" / "sessions.db"
    storage = SessionStorage(path)
    assert storage.prepare() is True
    assert path.exists()
    assert storage.enabled is True


def test_storage_prepare_reports_unwritable_path(tmp_path: Path) -> None:
    """Как /var/lib/chat-bot без StateDirectory: писать некуда, персист выключен."""
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    storage = SessionStorage(blocker / "sessions.db")
    assert storage.prepare() is False
    assert storage.enabled is False


def test_storage_prepare_without_path() -> None:
    assert SessionStorage(None).prepare() is False


@pytest.mark.asyncio
async def test_storage_warns_once_on_disable(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    storage = SessionStorage(blocker / "sessions.db")
    with caplog.at_level("WARNING"):
        await storage.save(1, "a")
        await storage.save(1, "b")
    assert len([r for r in caplog.records if "persist отключён" in r.message]) == 1


# --- SessionStore + диск --------------------------------------------------


@pytest.mark.asyncio
async def test_multiple_sessions_survive_restart(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    store = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    first = await store.ensure_loaded(22)
    first.add("user", "первая тема", 40)
    await store.save(22, first)
    second = store.create(22, "Вторая тема")
    second.add("user", "вторая тема", 40)
    await store.save(22, second)

    fresh = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    restored = await fresh.ensure_loaded(22)
    assert fresh.active_name(22) == "Вторая тема"
    assert [m.content for m in restored.history] == ["вторая тема"]
    sessions = fresh.list_sessions(22)
    assert len(sessions) == 2
    assert fresh.select(22, sessions[0].id) is not None
    assert [m.content for m in fresh.get(22).history] == ["первая тема"]


@pytest.mark.asyncio
async def test_deleted_session_stays_deleted_after_restart(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    store = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    first = await store.ensure_loaded(44)
    first.add("user", "удаляемая тема", 40)
    store.create(44, "Оставить")
    kept = store.active_id(44)
    await store.save(44, store.get(44))

    sessions = store.list_sessions(44)
    doomed = next(s.id for s in sessions if s.id != kept)
    assert store.delete(44, doomed) == DELETE_OK
    await store.save(44, store.get(44))

    fresh = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    await fresh.ensure_loaded(44)
    names = [s.name for s in fresh.list_sessions(44)]
    assert names == ["Оставить"]
    assert fresh.session_name(44, doomed) is None


@pytest.mark.asyncio
async def test_legacy_single_session_payload_migrates(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    storage = SessionStorage(path)
    legacy = dump(
        _settings(),
        [Message(role="user", content="сохранённая история")],
        CompressionState(summary="сводка"),
    )
    await storage.save(33, legacy)

    store = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    restored = await store.ensure_loaded(33)
    assert store.active_name(33) == "Основная"
    assert [m.content for m in restored.history] == ["сохранённая история"]
    assert restored.compression.summary == "сводка"


@pytest.mark.asyncio
async def test_ensure_loaded_restores_session_after_restart(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    store = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    session = await store.ensure_loaded(5)
    session.settings.model = MODEL_IDS[2]
    session.settings.system = "по-русски"
    session.add("user", "вопрос", 40)
    session.add("assistant", "ответ", 40)
    session.compression.summary = "сводка"
    await store.save(5, session)

    # «Рестарт»: новый store и новое хранилище читают тот же файл.
    fresh = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    restored = await fresh.ensure_loaded(5)
    assert restored.settings.model == MODEL_IDS[2]
    assert restored.settings.system == "по-русски"
    assert [m.content for m in restored.history] == ["вопрос", "ответ"]
    assert restored.compression.summary == "сводка"


@pytest.mark.asyncio
async def test_last_tokens_survive_restart(tmp_path: Path) -> None:
    """Факт usage пишется в payload v3 и читается обратно в сессию."""
    path = tmp_path / "sessions.db"
    store = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    session = await store.ensure_loaded(6)
    session.add("user", "вопрос", 40)
    session.last_input_tokens = 56_000
    session.last_estimate_tokens = 23_000
    await store.save(6, session)

    fresh = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    restored = await fresh.ensure_loaded(6)
    assert restored.last_input_tokens == 56_000
    assert restored.last_estimate_tokens == 23_000


@pytest.mark.asyncio
async def test_ensure_loaded_fresh_user_gets_defaults(tmp_path: Path) -> None:
    store = SessionStore(
        _settings(MODEL_IDS[0]),
        max_history=40,
        storage=SessionStorage(tmp_path / "s.db"),
    )
    session = await store.ensure_loaded(9)
    assert session.settings.model == MODEL_IDS[0]
    assert session.history == []
    assert session.compression.summary == ""


@pytest.mark.asyncio
async def test_renamed_session_survives_restart(tmp_path: Path) -> None:
    """Имя хранится в payload v3 — переименование не теряется при рестарте."""
    path = tmp_path / "sessions.db"
    store = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    session = await store.ensure_loaded(77)
    store.rename_active(77, "Проект X")
    await store.save(77, session)

    fresh = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    await fresh.ensure_loaded(77)
    assert fresh.active_name(77) == "Проект X"


@pytest.mark.asyncio
async def test_ensure_loaded_reads_disk_only_once(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    store = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    session = await store.ensure_loaded(1)
    session.add("user", "сохранённое", 40)
    await store.save(1, session)
    # Дальше источник правды — память: диск не должен затирать более свежее.
    session.add("user", "свежее", 40)
    again = await store.ensure_loaded(1)
    assert again is session
    assert [m.content for m in again.history] == ["сохранённое", "свежее"]


@pytest.mark.asyncio
async def test_ensure_loaded_survives_unreadable_payload(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    storage = SessionStorage(path)
    await storage.save(4, "{битый json")
    store = SessionStore(_settings(), max_history=40, storage=storage)
    session = await store.ensure_loaded(4)
    assert session.history == []
    assert session.settings.model == _settings().model


@pytest.mark.asyncio
async def test_save_and_forget_are_noops_without_storage() -> None:
    store = SessionStore(_settings(), max_history=40)
    session = await store.ensure_loaded(1)
    await store.save(1, session)
    await store.forget(1, session)
    assert store.storage is None


@pytest.mark.asyncio
async def test_forget_clears_history_but_keeps_settings(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    store = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    session = await store.ensure_loaded(1)
    session.settings.system = "оставить"
    session.add("user", "старое", 40)
    await store.save(1, session)
    session.reset_history()
    await store.forget(1, session)

    fresh = SessionStore(_settings(), max_history=40, storage=SessionStorage(path))
    restored = await fresh.ensure_loaded(1)
    assert restored.history == []
    assert restored.settings.system == "оставить"


@pytest.mark.asyncio
async def test_concurrent_ensure_loaded_reads_storage_once(tmp_path: Path) -> None:
    storage = SessionStorage(tmp_path / "sessions.db")
    await storage.save(123, _dump(history=[Message(role="user", content="сохранено")]))

    original_load = storage.load
    load_calls = 0

    async def delayed_load(chat_id: int) -> str | None:
        nonlocal load_calls
        load_calls += 1
        await asyncio.sleep(0.02)
        return await original_load(chat_id)

    storage.load = delayed_load  # type: ignore[method-assign]
    store = SessionStore(_settings(), max_history=40, storage=storage)

    first, second = await asyncio.gather(
        store.ensure_loaded(123),
        store.ensure_loaded(123),
    )

    assert load_calls == 1
    assert first is second
    assert [message.content for message in first.history] == ["сохранено"]


@pytest.mark.asyncio
async def test_session_usage_totals_survive_restart(tmp_path: Path) -> None:
    path = tmp_path / "sessions.db"
    store = SessionStore(
        _settings(),
        max_history=40,
        storage=SessionStorage(path),
    )
    session = await store.ensure_loaded(456)
    session.total_input_tokens = 1234
    session.total_output_tokens = 567
    session.total_cost_rub = 0.42
    await store.save(456, session)

    fresh = SessionStore(
        _settings(),
        max_history=40,
        storage=SessionStorage(path),
    )
    restored = await fresh.ensure_loaded(456)

    assert restored.total_input_tokens == 1234
    assert restored.total_output_tokens == 567
    assert restored.total_cost_rub == pytest.approx(0.42)
