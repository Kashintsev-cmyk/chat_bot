"""Компрессия истории: порог, суммаризация, PTL-retry, cooldown, контекст."""

from __future__ import annotations

import pytest

from chat_bot.compression import (
    MIN_TOTAL,
    CompressionState,
    build_context,
    compress,
    split_point,
)
from chat_bot.llm import ContextLengthError, LLMError
from chat_bot.messages import Message


def _dialog(pairs: int) -> list[Message]:
    msgs: list[Message] = []
    for i in range(pairs):
        msgs.append(Message(role="user", content=f"q{i}"))
        msgs.append(Message(role="assistant", content=f"a{i}"))
    return msgs


def test_split_point_none_when_short() -> None:
    assert split_point(_dialog(2), keep_recent=2) is None


def test_split_point_cuts_on_user_boundary() -> None:
    history = _dialog(8)  # 16 сообщений
    cut = split_point(history, keep_recent=6)
    assert cut is not None
    assert history[cut].role == "user"
    assert cut + 6 >= len(history) - 1


def test_split_point_none_when_keep_covers_all() -> None:
    history = _dialog(6)
    assert split_point(history, keep_recent=len(history)) is None


def test_split_point_threshold_constant() -> None:
    assert MIN_TOTAL == 10
    assert split_point(_dialog(4), keep_recent=2) is None


async def test_compress_returns_recent_and_stores_summary() -> None:
    history = _dialog(8)
    state = CompressionState()
    calls: list[str] = []

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        calls.append(model)
        return "  краткая сводка  "

    result = await compress(
        state, history, keep_recent=4, summary_model="m-haiku", summarize=fake
    )
    assert result is not None
    assert len(result) < len(history)
    assert state.summary == "краткая сводка"
    assert calls == ["m-haiku"]


async def test_compress_ptl_retry_drops_old_rounds() -> None:
    history = _dialog(12)
    state = CompressionState()
    sizes: list[int] = []

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        sizes.append(len(msgs[1]["content"]))
        if len(sizes) == 1:
            raise ContextLengthError("maximum context length exceeded")
        return "ok"

    result = await compress(
        state, history, keep_recent=4, summary_model="m", summarize=fake
    )
    assert result is not None
    assert len(sizes) == 2
    assert sizes[1] < sizes[0]


async def test_compress_failure_increments_streak_then_cooldown() -> None:
    history = _dialog(8)
    state = CompressionState()

    async def boom(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        raise LLMError("500")

    for _ in range(2):
        assert (
            await compress(
                state, history, keep_recent=4, summary_model="m", summarize=boom
            )
            is None
        )
    assert state.cooldown > 0
    # Во время cooldown сжатие не вызывается вовсе.
    called = False

    async def never(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        nonlocal called
        called = True
        return "x"

    assert (
        await compress(
            state, history, keep_recent=4, summary_model="m", summarize=never
        )
        is None
    )
    assert called is False


def test_build_context_includes_system_and_summary() -> None:
    state = CompressionState(summary="сводка")
    history = [Message(role="user", content="привет")]
    ctx = build_context(state, history, system="будь краток")
    assert ctx[0]["role"] == "system"
    assert "будь краток" in ctx[0]["content"]
    assert "сводка" in ctx[0]["content"]
    assert ctx[1] == {"role": "user", "content": "привет"}


def test_build_context_without_system_or_summary() -> None:
    ctx = build_context(CompressionState(), [Message(role="user", content="x")], "")
    assert ctx == [{"role": "user", "content": "x"}]


@pytest.mark.parametrize("n", [0, 1])
def test_split_point_tiny_history(n: int) -> None:
    assert split_point(_dialog(n), keep_recent=1) is None
