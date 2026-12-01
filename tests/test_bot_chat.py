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


def _app(llm: RecordingLLM, *, max_history: int = 100) -> tuple[BotApp, SessionStore]:
    store = SessionStore(defaults=UserSettings(model=MODEL), max_history=max_history)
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


@pytest.mark.asyncio
async def test_chat_keeps_history_if_forced_compression_fails(monkeypatch) -> None:
    async def fail_compression(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr("chat_bot.bot.compress", fail_compression)
    llm = RecordingLLM()
    app, store = _app(llm, max_history=10)
    session = store.get(UID)
    for index in range(5):
        session.add("user", f"вопрос {index}", store.max_history)
        session.add("assistant", f"ответ {index}", store.max_history)
    history_before = list(session.history)
    message = FakeMessage()

    await app._chat(message, session, "новый вопрос")  # type: ignore[arg-type]

    assert session.history == history_before
    assert not llm.calls
    assert any("не удалось сжать историю" in text.lower() for text in message.answers)


@pytest.mark.asyncio
async def test_unlimited_history_does_not_force_compression_or_trim() -> None:
    llm = RecordingLLM()
    app, store = _app(llm, max_history=0)
    session = store.get(UID)
    for index in range(8):
        session.add("user", f"вопрос {index}", store.max_history)
        session.add("assistant", f"ответ {index}", store.max_history)

    await app._chat(FakeMessage(), session, "новый вопрос")  # type: ignore[arg-type]

    assert len(llm.calls) == 1
    assert not session.compression.summary
    assert len(session.history) == 18
    assert session.history[0].content == "вопрос 0"


@pytest.mark.asyncio
async def test_chat_does_not_force_compress_before_positive_history_limit() -> None:
    llm = RecordingLLM()
    app, store = _app(llm, max_history=20)
    session = store.get(UID)
    for index in range(9):
        session.add("user", f"вопрос {index}", store.max_history)
        session.add("assistant", f"ответ {index}", store.max_history)

    await app._chat(FakeMessage(), session, "новый вопрос")  # type: ignore[arg-type]

    assert len(llm.calls) == 1
    assert not session.compression.summary
    assert len(session.history) == store.max_history


@pytest.mark.asyncio
async def test_chat_compresses_before_history_limit_trims_prefix() -> None:
    llm = RecordingLLM()
    app, store = _app(llm, max_history=10)
    session = store.get(UID)
    for index in range(5):
        session.add("user", f"вопрос {index}", store.max_history)
        session.add("assistant", f"ответ {index}", store.max_history)

    await app._chat(FakeMessage(), session, "новый вопрос")  # type: ignore[arg-type]

    assert len(llm.calls) == 2  # суммаризация перед обычным запросом
    assert session.compression.summary == "ok"
    assert len(session.history) <= store.max_history
    assert "вопрос 0" not in [item.content for item in session.history]
    assert "вопрос 2" in [item.content for item in session.history]
    assert "Сводка диалога:" in llm.calls[1]["messages"][0]["content"]


def test_export_document_has_utf8_bom_and_readable_russian() -> None:
    app, _ = _app(RecordingLLM())

    document = app._export_active_document(UID)

    assert document.data.startswith(b"\xef\xbb\xbf")
    assert "# Сессия: Основная" in document.data.decode("utf-8-sig")


@pytest.mark.asyncio
async def test_chat_can_return_full_completion_without_telegram_send() -> None:
    answer = "полный ответ " * 1_000
    llm = RecordingLLM()
    llm.completion = Completion(text=answer)
    app, store = _app(llm)
    session = store.get(UID)
    message = FakeMessage()

    completion = await app._chat(
        message,  # type: ignore[arg-type]
        session,
        "покажи полный ответ",
        history_before=len(session.history),
        return_completion=True,
    )

    assert completion is llm.completion
    assert completion.text == answer
    assert message.answers == []
    assert session.history[-1].content == answer


@pytest.mark.asyncio
async def test_chat_uses_exact_routerai_generation_usage(monkeypatch) -> None:
    from types import SimpleNamespace

    llm = RecordingLLM()
    llm.completion = Completion(
        text="ответ",
        # prompt_tokens включает cached tokens: 327 uncached + 140704 cached.
        input_tokens=141031,
        output_tokens=4050,
        cache_read_tokens=140704,
        cost=None,
        response_id="rai-test-generation",
    )
    app, store = _app(llm)
    session = store.get(UID)
    expected_session_id = store.active_id(UID)

    def fake_fetch(base_url: str, api_key: str, generation_id: str):
        assert generation_id == "rai-test-generation"
        return SimpleNamespace(
            session_id=expected_session_id,
            input_tokens=327,
            cached_input_tokens=140704,
            output_tokens=4050,
            cost=0.3705718210584,
        )

    monkeypatch.setattr("chat_bot.bot.fetch_generation", fake_fetch)

    await app._chat(
        FakeMessage(),  # type: ignore[arg-type]
        session,
        "вопрос",
        return_completion=True,
    )

    assert session.last_input_tokens == 141031
    assert session.total_input_tokens == 327
    assert session.total_cache_read_tokens == 140704
    assert session.total_output_tokens == 4050
    assert session.total_cost_rub == pytest.approx(0.3705718210584)


@pytest.mark.asyncio
async def test_chat_falls_back_if_routerai_session_id_mismatches(monkeypatch) -> None:
    from types import SimpleNamespace

    llm = RecordingLLM()
    llm.completion = Completion(
        text="ответ",
        input_tokens=100,
        output_tokens=20,
        cache_read_tokens=30,
        cost=0.25,
        response_id="rai-test-generation",
    )
    app, store = _app(llm)
    session = store.get(UID)

    monkeypatch.setattr(
        "chat_bot.bot.fetch_generation",
        lambda *args: SimpleNamespace(
            session_id="different-session",
            input_tokens=900,
            cached_input_tokens=800,
            output_tokens=700,
            cost=9.99,
        ),
    )

    await app._chat(
        FakeMessage(),  # type: ignore[arg-type]
        session,
        "вопрос",
        return_completion=True,
    )

    assert session.total_input_tokens == 100
    assert session.total_cache_read_tokens == 30
    assert session.total_output_tokens == 20
    assert session.total_cost_rub == pytest.approx(0.25)
