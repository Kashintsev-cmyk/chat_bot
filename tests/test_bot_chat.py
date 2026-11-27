"""N2: настройки сессии должны доезжать до параметров запроса к модели."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from chat_bot.bot import BotApp
from chat_bot.config import Settings
from chat_bot.llm import Completion, build_request_kwargs
from chat_bot.models import MODELS, get_model
from chat_bot.settings import UserSettings
from chat_bot.state import SessionStore

UID = 201821839
MODEL = "anthropic/claude-sonnet-5.5"


class RecordingLLM:
    """Запоминает kwargs каждого вызова complete()."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.completion = Completion(text="ok")

    async def complete(self, **kwargs: Any) -> Completion:
        self.calls.append(kwargs)
        return self.completion

    async def close(self) -> None:
        return None


class FakeMessage:
    def __init__(self, *, user_id: int = UID, chat_id: int | None = None) -> None:
        self.text = "привет"
        self.caption = None
        self.photo: list[Any] = []
        self.document = None
        self.bot = SimpleNamespace()
        self.from_user = SimpleNamespace(id=user_id)
        # В личке chat_id совпадает с user_id — так и по умолчанию.
        self.chat = SimpleNamespace(id=user_id if chat_id is None else chat_id)
        self.answers: list[str] = []

    async def answer(self, text: str, **kwargs: Any) -> FakeMessage:
        self.answers.append(text)
        return self

    async def edit_text(self, text: str, **kwargs: Any) -> None:
        self.answers.append(text)

    async def delete(self) -> None:
        return None


def _settings() -> Settings:
    return Settings(
        bot_token="1:x",
        routerai_api_key="k",
        default_model=MODEL,
        allowed_user_ids=frozenset({UID}),
    )


def _app(llm: RecordingLLM) -> tuple[BotApp, SessionStore]:
    store = SessionStore(defaults=UserSettings(model=MODEL), max_history=100)
    return BotApp(_settings(), store, llm), store  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_empty_completion_is_not_saved_and_previous_history_is_kept() -> None:
    llm = RecordingLLM()
    llm.completion = Completion(text="  ", input_tokens=10, output_tokens=2, cost=0.1)
    app, store = _app(llm)
    session = store.get(UID)
    session.add("assistant", "предыдущий ответ", store.max_history)
    message = FakeMessage()

    await app._chat(
        message,  # type: ignore[arg-type]
        session,
        "новый вопрос",
        history_before=len(session.history),
    )

    assert [(item.role, item.content) for item in session.history] == [
        ("assistant", "предыдущий ответ")
    ]
    assert message.answers == ["Модель вернула пустой ответ. Попробуйте ещё раз."]
    assert len(llm.calls) == 1  # пустой ответ не запускает платный автоповтор


@pytest.mark.asyncio
async def test_chat_forwards_verbosity() -> None:
    """Раньше параметр терялся: UI менял настройку, а запрос шёл без неё."""
    llm = RecordingLLM()
    app, store = _app(llm)
    session = store.get(UID)
    session.settings.verbosity = "high"

    await app._chat(FakeMessage(), session, "привет")  # type: ignore[arg-type]

    assert llm.calls[0]["verbosity"] == "high"


@pytest.mark.asyncio
async def test_chat_forwards_all_session_params() -> None:
    llm = RecordingLLM()
    app, store = _app(llm)
    session = store.get(UID)
    session.settings.verbosity = "low"
    session.settings.reasoning_effort = "high"
    session.settings.max_tokens = 8192

    await app._chat(FakeMessage(), session, "привет")  # type: ignore[arg-type]

    call = llm.calls[0]
    assert call["reasoning_effort"] == "high"
    assert call["max_tokens"] == 8192
    assert call["model"] == MODEL


@pytest.mark.asyncio
async def test_verbosity_reaches_request_kwargs() -> None:
    """Сквозная проверка: значение из сессии попадает в тело запроса."""
    llm = RecordingLLM()
    app, store = _app(llm)
    session = store.get(UID)
    session.settings.verbosity = "xhigh"

    await app._chat(FakeMessage(), session, "привет")  # type: ignore[arg-type]

    call = dict(llm.calls[0])
    kwargs = build_request_kwargs(
        MODELS[call.pop("model")], call.pop("messages"), **call
    )
    assert kwargs["verbosity"] == "xhigh"


@pytest.mark.asyncio
async def test_verbosity_survives_model_switch() -> None:
    """После смены модели настройка остаётся валидной и доезжает."""
    llm = RecordingLLM()
    app, store = _app(llm)
    session = store.get(UID)
    session.settings.verbosity = "high"
    target = get_model("openai/gpt-6.1-sol")
    assert target is not None
    session.settings.model = target.id
    session.settings.clamp_to_model(target)

    await app._chat(FakeMessage(), session, "привет")  # type: ignore[arg-type]

    assert llm.calls[0]["model"] == "openai/gpt-6.1-sol"
    assert llm.calls[0]["verbosity"] == "high"


def test_export_document_has_utf8_bom_and_readable_russian() -> None:
    app, _ = _app(RecordingLLM())

    document = app._export_active_document(UID)

    assert document.data.startswith(b"\xef\xbb\xbf")
    assert "# Сессия: Основная" in document.data.decode("utf-8-sig")
