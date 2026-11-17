"""P1.3: ключ сессии — chat_id, а доступ — по user_id.

Проверяем через настоящий aiogram-роутер (Dispatcher.feed_update), сети нет:
исходящие вызовы Telegram перехватываются.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, Update, User

from chat_bot.bot import BotApp
from chat_bot.config import Settings
from chat_bot.settings import UserSettings
from chat_bot.state import SessionStore

UID = 201821839
OTHER_UID = 555000111
GROUP_ID = -1001234567890
OTHER_GROUP_ID = -1009876543210
MODEL = "anthropic/claude-sonnet-5.5"


class _NoLLM:
    async def complete(self, **kwargs: Any) -> Any:
        raise AssertionError("для команд модель не нужна")


class RecordingBot(Bot):
    def __init__(self) -> None:
        super().__init__(token="1:x")
        self.sent: list[str] = []

    async def __call__(self, method: Any, request_timeout: int | None = None) -> Any:
        if isinstance(method, SendMessage):
            self.sent.append(method.text)
        return None


def _settings(allowed: frozenset[int] = frozenset({UID})) -> Settings:
    return Settings(
        bot_token="1:x",
        routerai_api_key="k",
        default_model=MODEL,
        allowed_user_ids=allowed,
    )


@pytest.fixture
def store() -> SessionStore:
    return SessionStore(defaults=UserSettings(model=MODEL), max_history=100)


def _update(
    text: str, *, chat_id: int, user_id: int, chat_type: str = "private"
) -> Update:
    message = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=chat_id, type=chat_type),
        from_user=User(id=user_id, is_bot=False, first_name="t"),
        text=text,
    )
    return Update(update_id=1, message=message)


async def _feed(
    store: SessionStore,
    text: str,
    *,
    chat_id: int,
    user_id: int = UID,
    chat_type: str = "private",
    allowed: frozenset[int] = frozenset({UID}),
) -> list[str]:
    app = BotApp(_settings(allowed), store, _NoLLM())  # type: ignore[arg-type]
    bot = RecordingBot()
    dp = Dispatcher()
    dp.include_router(app.build_router())
    try:
        await dp.feed_update(
            bot,
            _update(text, chat_id=chat_id, user_id=user_id, chat_type=chat_type),
        )
    finally:
        await bot.session.close()
    return bot.sent


def _verbosity_line(sent: list[str]) -> str:
    """Строка «Verbosity: X» из HTML-вывода /settings (без ложных срабатываний)."""
    line = next(ln for ln in sent[-1].splitlines() if "Verbosity" in ln)
    return line.rsplit("<b>", 1)[-1].rstrip("</b>")


@pytest.mark.asyncio
async def test_group_session_keyed_by_chat_id(store: SessionStore) -> None:
    """В группе ключ — id группы, а не id автора сообщения."""
    store.get(GROUP_ID).settings.verbosity = "max"

    sent = await _feed(
        store, "/settings", chat_id=GROUP_ID, user_id=UID, chat_type="group"
    )

    # Ответ собран из групповой сессии (там verbosity=max), а не из пустой личной.
    assert _verbosity_line(sent) == "max"
    assert store.get(UID).settings.verbosity != "max"


@pytest.mark.asyncio
async def test_dm_and_group_do_not_share_history(store: SessionStore) -> None:
    """Раньше DM и группа одного юзера делили историю — теперь это разные сессии."""
    dm = store.get(UID)
    dm.settings.system = "из лички"

    await _feed(store, "/settings", chat_id=GROUP_ID, user_id=UID, chat_type="group")

    assert store.get(UID).settings.system == "из лички"
    assert store.get(GROUP_ID).settings.system != "из лички"


@pytest.mark.asyncio
async def test_members_of_one_group_share_session(store: SessionStore) -> None:
    """История — свойство чата: два разрешённых участника видят одну сессию."""
    allowed = frozenset({UID, OTHER_UID})
    store.get(GROUP_ID).settings.verbosity = "max"

    sent = await _feed(
        store,
        "/settings",
        chat_id=GROUP_ID,
        user_id=OTHER_UID,
        chat_type="group",
        allowed=allowed,
    )

    # Ответ второго участника собран из групповой сессии, заведённой первым.
    assert _verbosity_line(sent) == "max"


@pytest.mark.asyncio
async def test_different_groups_are_isolated(store: SessionStore) -> None:
    store.get(GROUP_ID).settings.verbosity = "max"

    sent = await _feed(
        store, "/settings", chat_id=OTHER_GROUP_ID, user_id=UID, chat_type="group"
    )

    assert _verbosity_line(sent) == "medium"
    assert store.get(GROUP_ID).settings.verbosity == "max"


@pytest.mark.asyncio
async def test_access_still_checked_by_user_id(store: SessionStore) -> None:
    """Ключ сменился на чат — но доступ по-прежнему по человеку."""
    sent = await _feed(
        store, "/settings", chat_id=GROUP_ID, user_id=OTHER_UID, chat_type="group"
    )

    assert sent == ["Доступ закрыт."]
    assert store.get(GROUP_ID).settings.verbosity == UserSettings(model=MODEL).verbosity


@pytest.mark.asyncio
async def test_empty_allowlist_opens_access(store: SessionStore) -> None:
    """Пустой ALLOWED_USER_IDS — доступ всем; ключ всё равно по чату."""
    sent = await _feed(
        store,
        "/settings",
        chat_id=GROUP_ID,
        user_id=OTHER_UID,
        chat_type="group",
        allowed=frozenset(),
    )

    assert sent != ["Доступ закрыт."]
