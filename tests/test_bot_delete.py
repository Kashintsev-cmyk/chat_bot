"""Удаление сессий через callback'и меню — сквозная проверка веток _on_menu.

Диспетчер aiogram не поднимается, но объекты берутся настоящие
(Message / CallbackQuery): `_on_menu` проверяет `isinstance(msg, Message)`
и на заглушках молча выходит через ранний return. Сетевые методы
(`Message.edit_text`, `CallbackQuery.answer`) подменяются — они только
записывают, что бот пытался отправить.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram.types import CallbackQuery, Chat, Message, User

from chat_bot.bot import BotApp
from chat_bot.config import Settings
from chat_bot.models import MODEL_IDS
from chat_bot.settings import UserSettings
from chat_bot.state import SessionStore

UID = 111
CHAT = 42
MODEL = MODEL_IDS[1]


def _settings() -> Settings:
    return Settings(
        bot_token="1:x",
        routerai_api_key="k",
        default_model=MODEL,
        allowed_user_ids=frozenset({UID}),
    )


def _app() -> tuple[BotApp, SessionStore]:
    store = SessionStore(defaults=UserSettings(model=MODEL), max_history=100)
    return BotApp(_settings(), store, None), store  # type: ignore[arg-type]


class Sent:
    """Что бот попытался отправить: текст и вложения."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.markups: list[Any] = []
        self.alerts: list[tuple[str | None, bool]] = []


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Sent:
    box = Sent()

    async def fake_edit(self: Message, text: str, **kwargs: Any) -> None:
        box.texts.append(text)
        box.markups.append(kwargs.get("reply_markup"))

    async def fake_answer(
        self: CallbackQuery, text: str | None = None, show_alert: bool = False
    ) -> None:
        box.alerts.append((text, show_alert))

    monkeypatch.setattr(Message, "edit_text", fake_edit)
    monkeypatch.setattr(CallbackQuery, "answer", fake_answer)
    return box


def _callback(data: str) -> CallbackQuery:
    message = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=CHAT, type="private"),
        text="сессии",
    )
    return CallbackQuery(
        id="1",
        from_user=User(id=UID, is_bot=False, first_name="Тест"),
        chat_instance="ci",
        message=message,
        data=data,
    )


async def _seed(store: SessionStore) -> tuple[str, str]:
    """Две сессии: первая с историей, вторая активная."""
    first = await store.ensure_loaded(CHAT)
    first.add("user", "старая тема", store.max_history)
    store.create(CHAT, "Вторая")
    await store.save(CHAT, store.get(CHAT))
    a, b = store.list_sessions(CHAT)
    return a.id, b.id


async def _press(app: BotApp, data: str) -> None:
    await app._on_menu(_callback(data))


@pytest.mark.asyncio
async def test_repeated_new_session_reuses_empty_session(sent: Sent) -> None:
    app, store = _app()
    await store.ensure_loaded(CHAT)

    await _press(app, "st:sessions:new")
    empty_id = store.active_id(CHAT)
    await _press(app, "st:sessions:new")

    assert store.count(CHAT) == 2
    assert store.active_id(CHAT) == empty_id
    assert "Уже есть пустая сессия" in sent.texts[-1]


@pytest.mark.asyncio
async def test_new_session_creates_another_after_active_empty_session_has_content(
    sent: Sent,
) -> None:
    app, store = _app()
    await store.ensure_loaded(CHAT)
    await _press(app, "st:sessions:new")
    await store.ensure_loaded(CHAT)
    store.get(CHAT).add("user", "новая тема", store.max_history)
    populated_id = store.active_id(CHAT)

    await _press(app, "st:sessions:new")

    assert store.count(CHAT) == 2
    assert store.active_id(CHAT) != populated_id
    assert store.history_len(CHAT, store.active_id(CHAT)) == 0


@pytest.mark.asyncio
async def test_delete_button_shows_confirmation_without_deleting(
    sent: Sent,
) -> None:
    app, store = _app()
    first_id, _ = await _seed(store)

    await _press(app, f"st:del:{first_id}")

    assert store.count(CHAT) == 2, "подтверждение не должно удалять сразу"
    assert "Удалить сессию?" in sent.texts[0]
    assert "1 сообщ" in sent.texts[0]
    buttons = [
        btn.callback_data for row in sent.markups[0].inline_keyboard for btn in row
    ]
    assert buttons == [f"st:delok:{first_id}", "st:sessions"]


@pytest.mark.asyncio
async def test_confirm_deletes_and_reopens_list(sent: Sent) -> None:
    app, store = _app()
    first_id, second_id = await _seed(store)

    await _press(app, f"st:delok:{first_id}")

    assert store.count(CHAT) == 1
    assert store.session_name(CHAT, first_id) is None
    assert store.session_name(CHAT, second_id) == "Вторая"
    assert sent.alerts[0][0] is not None
    assert "удалена" in str(sent.alerts[0][0])
    # Список перерисован — вторая сессия видна на кнопке.
    assert "Вторая" in sent.texts[-1] or "Сессии" in sent.texts[-1]


@pytest.mark.asyncio
async def test_delok_prefix_is_not_swallowed_by_del_prefix(sent: Sent) -> None:
    """`st:delok:` не должен попадать в ветку `st:del:` — иначе удаление молчит."""
    app, store = _app()
    first_id, _ = await _seed(store)

    await _press(app, f"st:delok:{first_id}")

    assert store.count(CHAT) == 1


@pytest.mark.asyncio
async def test_delete_refuses_to_remove_last_session(sent: Sent) -> None:
    app, store = _app()
    await store.ensure_loaded(CHAT)
    only_id = store.active_id(CHAT)

    await _press(app, f"st:del:{only_id}")

    assert store.count(CHAT) == 1
    assert sent.texts == []
    assert sent.alerts[0][1] is True  # показан алерт


@pytest.mark.asyncio
async def test_delete_last_session_via_confirm_also_refused(sent: Sent) -> None:
    """Кнопку подтверждения могли нажать после того, как сессия стала последней."""
    app, store = _app()
    await store.ensure_loaded(CHAT)
    only_id = store.active_id(CHAT)

    await _press(app, f"st:delok:{only_id}")

    assert store.count(CHAT) == 1
    assert sent.alerts[0][1] is True


@pytest.mark.asyncio
async def test_delete_unknown_session_alerts(sent: Sent) -> None:
    app, store = _app()
    await _seed(store)

    await _press(app, "st:del:нет-такого")

    assert store.count(CHAT) == 2
    assert sent.alerts[0][0] == "Сессия не найдена."


@pytest.mark.asyncio
async def test_deleting_active_session_makes_first_remaining_active(
    sent: Sent,
) -> None:
    app, store = _app()
    first_id, second_id = await _seed(store)
    assert store.active_id(CHAT) == second_id

    await _press(app, f"st:delok:{second_id}")

    assert store.active_id(CHAT) == first_id
    assert [m.content for m in store.get(CHAT).history] == ["старая тема"]
