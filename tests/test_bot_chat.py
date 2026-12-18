"""N2: настройки сессии должны доезжать до параметров запроса к модели."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from chat_bot import bot as bot_module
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
async def test_file_tool_is_available_only_to_configured_telegram_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    llm = RecordingLLM()
    app, store = _app(llm)
    app.settings = replace(
        app.settings,
        debug_file_access=True,
        debug_file_root=str(tmp_path),
        debug_file_user_id=UID,
    )
    reads: list[dict[str, Any]] = []

    def fake_read(path: str, **kwargs: Any) -> str:
        reads.append({"path": path, **kwargs})
        return "содержимое файла"

    monkeypatch.setattr(bot_module, "read_text_file", fake_read)
    captured: list[dict[str, Any]] = []

    async def fake_ptl(llm, **kwargs):
        captured.append(kwargs)
        return llm.completion, kwargs["history"]

    monkeypatch.setattr(bot_module, "complete_with_ptl_retry", fake_ptl)

    await app._chat(
        FakeMessage(),  # type: ignore[arg-type]
        store.get(UID),
        "прочитай README",
        history_before=0,
    )

    allowed_call = captured[-1]
    assert allowed_call["tools"][0]["function"]["name"] == "read_file"
    handler = allowed_call["tool_handler"]
    assert callable(handler)
    assert handler("read_file", {"path": "README.md"}) == "содержимое файла"
    assert reads == [
        {
            "path": "README.md",
            "enabled": True,
            "requester_id": UID,
            "allowed_user_id": UID,
            "root": tmp_path,
        }
    ]

    other_llm = RecordingLLM()
    other_app, other_store = _app(other_llm)
    other_app.settings = app.settings
    await other_app._chat(
        FakeMessage(user_id=UID + 1),  # type: ignore[arg-type]
        other_store.get(UID + 1),
        "прочитай README",
        history_before=0,
    )

    denied_call = captured[-1]
    assert denied_call["tools"] is None
    assert denied_call["tool_handler"] is None


@pytest.mark.asyncio
async def test_authorized_user_reads_file_through_shared_chat_core(tmp_path) -> None:
    file_path = tmp_path / "notes.txt"
    file_path.write_text("Тестовое содержимое", encoding="utf-8")
    tool_call = {
        "id": "call-read-1",
        "type": "function",
        "function": {
            "name": "read_file",
            "arguments": '{"path":"notes.txt"}',
        },
    }

    class ToolCallingLLM:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        async def complete(self, **kwargs: Any) -> Completion:
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                return Completion(text="", tool_calls=(tool_call,))
            return Completion(text="В файле написано: Тестовое содержимое")

        async def close(self) -> None:
            return None

    llm = ToolCallingLLM()
    app, store = _app(llm)  # type: ignore[arg-type]
    app.settings = replace(
        app.settings,
        debug_file_access=True,
        debug_file_root=str(tmp_path),
        debug_file_user_id=UID,
    )

    completion = await app._chat(
        FakeMessage(),  # type: ignore[arg-type]
        store.get(UID),
        "Прочитай notes.txt",
        history_before=0,
        return_completion=True,
    )

    assert completion is not None
    assert completion.text == "В файле написано: Тестовое содержимое"
    assert len(llm.calls) == 2
    assert llm.calls[0]["tools"][0]["function"]["name"] == "read_file"
    second_messages = llm.calls[1]["messages"]
    assert second_messages[-1] == {
        "role": "tool",
        "tool_call_id": "call-read-1",
        "content": "Тестовое содержимое",
    }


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
    target = get_model("openai/gpt-6.2-sol")
    assert target is not None
    session.settings.model = target.id
    session.settings.clamp_to_model(target)

    await app._chat(FakeMessage(), session, "привет")  # type: ignore[arg-type]

    assert llm.calls[0]["model"] == "openai/gpt-6.2-sol"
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
async def test_chat_compresses_all_history_before_history_limit() -> None:
    llm = RecordingLLM()
    app, store = _app(llm, max_history=10)
    session = store.get(UID)
    for index in range(5):
        session.add("user", f"вопрос {index}", store.max_history)
        session.add("assistant", f"ответ {index}", store.max_history)

    await app._chat(FakeMessage(), session, "новый вопрос")  # type: ignore[arg-type]

    assert len(llm.calls) == 2  # суммаризация перед обычным запросом
    assert llm.calls[0]["model"] == session.settings.model
    assert session.compression.summary == "ok"
    assert len(session.history) <= store.max_history
    assert [item.content for item in session.history] == ["новый вопрос", "ok"]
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


@pytest.mark.asyncio
async def test_rollback_does_not_drop_previous_turn_answer(monkeypatch) -> None:
    """Устаревший history_before от второго запроса не должен срезать ответ первого."""
    import asyncio

    gate = asyncio.Event()
    calls: list[int] = []

    async def fake_ptl(llm, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            await gate.wait()
            return Completion(text="ответ A"), kwargs["history"]
        raise RuntimeError("boom")

    monkeypatch.setattr(bot_module, "complete_with_ptl_retry", fake_ptl)
    app, store = _app(RecordingLLM())
    session = store.get(UID)

    first = asyncio.create_task(
        app._chat(FakeMessage(), session, "A", history_before=0)  # type: ignore[arg-type]
    )
    await asyncio.sleep(0)  # первый запрос взял лок и ждёт модель
    stale = len(session.history)  # так считал бы вызывающий до захвата лока
    second = asyncio.create_task(
        app._chat(FakeMessage(), session, "B", history_before=stale)  # type: ignore[arg-type]
    )
    await asyncio.sleep(0)
    gate.set()
    await first
    await second

    assert [(item.role, item.content) for item in session.history] == [
        ("user", "A"),
        ("assistant", "ответ A"),
    ]


@pytest.mark.asyncio
async def test_cancel_during_generation_lookup_rolls_back_question(
    monkeypatch,
) -> None:
    import asyncio
    import time

    llm = RecordingLLM()
    llm.completion = Completion(text="ответ", input_tokens=10, response_id="rai-x")
    app, store = _app(llm)
    session = store.get(UID)

    def slow_fetch(*args: Any) -> None:
        time.sleep(0.3)

    monkeypatch.setattr("chat_bot.bot.fetch_generation", slow_fetch)
    task = asyncio.create_task(
        app._chat(FakeMessage(), session, "вопрос")  # type: ignore[arg-type]
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert session.history == []


@pytest.mark.asyncio
async def test_slow_generation_lookup_falls_back_to_completion_usage(
    monkeypatch,
) -> None:
    import time

    llm = RecordingLLM()
    llm.completion = Completion(
        text="ответ", input_tokens=100, output_tokens=20, response_id="rai-x"
    )
    app, store = _app(llm)
    session = store.get(UID)
    monkeypatch.setattr(bot_module, "_GENERATION_LOOKUP_TIMEOUT", 0.05)

    def slow_fetch(*args: Any) -> None:
        time.sleep(0.3)

    monkeypatch.setattr("chat_bot.bot.fetch_generation", slow_fetch)
    started = time.monotonic()
    await app._chat(
        FakeMessage(),  # type: ignore[arg-type]
        session,
        "вопрос",
        return_completion=True,
    )

    assert time.monotonic() - started < 0.25
    assert session.total_input_tokens == 100
    assert session.total_output_tokens == 20
    assert [item.role for item in session.history] == ["user", "assistant"]
