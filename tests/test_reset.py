"""N5: /reset должен сбрасывать настройки, а не только историю.

Проверяем через настоящий aiogram-роутер: прогоняем Update с командой через
Dispatcher, а исходящие вызовы Telegram перехватываем (сети нет).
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
from chat_bot.llm import Completion
from chat_bot.settings import UserSettings
from chat_bot.state import SessionStore

UID = 201821839
MODEL = "anthropic/claude-sonnet-5.5"


class _NoLLM:
    async def complete(self, **kwargs: Any) -> Completion:
        raise AssertionError("для этих команд модель не нужна")


class RecordingBot(Bot):
    """Bot, который никуда не ходит, а складывает исходящие сообщения в sent."""

    def __init__(self) -> None:
        super().__init__(token="1:x")
        self.sent: list[str] = []

    async def __call__(self, method: Any, request_timeout: int | None = None) -> Any:
        if isinstance(method, SendMessage):
            self.sent.append(method.text)
        return None


def _settings() -> Settings:
    return Settings(
        bot_token="1:x",
        routerai_api_key="k",
        default_model=MODEL,
        allowed_user_ids=frozenset({UID}),
    )


@pytest.fixture
def app_and_store() -> tuple[BotApp, SessionStore]:
    store = SessionStore(defaults=UserSettings(model=MODEL), max_history=100)
    return BotApp(_settings(), store, _NoLLM()), store  # type: ignore[arg-type]


def _update(text: str) -> Update:
    message = Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=Chat(id=UID, type="private"),
        from_user=User(id=UID, is_bot=False, first_name="t"),
        text=text,
    )
    return Update(update_id=1, message=message)


async def _feed(app: BotApp, text: str) -> list[str]:
    bot = RecordingBot()
    dp = Dispatcher()
    dp.include_router(app.build_router())
    try:
        await dp.feed_update(bot, _update(text))
    finally:
        await bot.session.close()
    return bot.sent


@pytest.mark.asyncio
async def test_help_promises_settings_reset(
    app_and_store: tuple[BotApp, SessionStore],
) -> None:
    app, _ = app_and_store
    sent = await _feed(app, "/help")
    assert "/reset" in sent[0]
    line = next(ln for ln in sent[0].splitlines() if "/reset" in ln)
    assert "настрой" in line.lower()


@pytest.mark.asyncio
async def test_reset_restores_settings(
    app_and_store: tuple[BotApp, SessionStore],
) -> None:
    app, store = app_and_store
    session = store.get(UID)
    session.settings.model = "anthropic/claude-opus-5.5"
    session.settings.verbosity = "max"
    session.settings.max_tokens = 16384
    session.settings.system = "будь краток"
    session.add("user", "привет", 100)

    await _feed(app, "/reset")

    assert session.settings.model == MODEL
    fresh = UserSettings(model=MODEL)
    assert session.settings.verbosity == fresh.verbosity
    assert session.settings.max_tokens == fresh.max_tokens
    assert session.settings.system == ""
    assert session.history == []


@pytest.mark.asyncio
async def test_reset_reports_settings_and_history(
    app_and_store: tuple[BotApp, SessionStore],
) -> None:
    app, store = app_and_store
    store.get(UID).settings.verbosity = "max"

    sent = await _feed(app, "/reset")

    assert "Настройки сброшены" in sent[-1]
    assert "история очищена" in sent[-1]


@pytest.mark.asyncio
async def test_new_keeps_settings_and_old_history(
    app_and_store: tuple[BotApp, SessionStore],
) -> None:
    app, store = app_and_store
    old = store.get(UID)
    old.settings.verbosity = "max"
    old.add("user", "старый вопрос", 100)

    await _feed(app, "/new Проект")

    current = store.get(UID)
    assert current is not old
    assert current.settings.verbosity == "max"
    assert current.history == []
    assert store.active_name(UID) == "Проект"
    assert old.history[0].content == "старый вопрос"
