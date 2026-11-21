import asyncio

import pytest

from chat_bot.llm import (
    ContextLengthError,
    LLMError,
    _with_retry,
    build_request_kwargs,
    is_context_length_error,
)
from chat_bot.models import get_model

# ---------- build_request_kwargs ----------


def test_kwargs_claude_no_sampling():
    m = get_model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        4096,
        "medium",
        temperature=0.5,
        top_p=0.9,
    )
    assert "temperature" not in kw
    assert "top_p" not in kw
    # 2026-11-21 (endpoints): у Haiku reasoning_effort поддерживают 0/5
    # endpoint'ов, поэтому параметр не отправляется вовсе — агрегат /models
    # обещал его ошибочно, и он молча игнорировался провайдером.
    assert "reasoning_effort" not in kw
    assert kw["max_tokens"] == 4096


def test_kwargs_reasoning_effort_gated_by_capability():
    """Параметр уходит только при caps.reasoning_effort=True (11/49 у flash)."""
    m = get_model("deepseek/deepseek-v4.1-flash-1017")
    assert m.capabilities.reasoning_effort is True
    kw = build_request_kwargs(m, [{"role": "user", "content": "hi"}], 4096, "medium")
    assert kw["reasoning_effort"] == "medium"

    haiku = get_model("anthropic/claude-haiku-5.5")
    assert haiku.capabilities.reasoning is True  # reasoning есть
    assert haiku.capabilities.reasoning_effort is False  # а градации нет
    kw = build_request_kwargs(
        haiku, [{"role": "user", "content": "hi"}], 4096, "medium"
    )
    assert "reasoning_effort" not in kw


def test_kwargs_deepseek_keeps_sampling():
    m = get_model("deepseek/deepseek-v4.1-flash-1017")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        4096,
        "low",
        temperature=0.5,
        top_p=0.9,
    )
    assert kw["temperature"] == 0.5
    assert kw["top_p"] == 0.9
    assert kw["reasoning_effort"] == "low"


def test_kwargs_invalid_reasoning_dropped():
    m = get_model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        4096,
        "supermax",
    )
    assert "reasoning_effort" not in kw


def test_kwargs_empty_reasoning_dropped():
    m = get_model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        4096,
        "",
    )
    assert "reasoning_effort" not in kw


def test_kwargs_max_tokens_clamped():
    m = get_model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        999_999,
        "",
    )
    assert kw["max_tokens"] == m.capabilities.max_output_tokens


def test_kwargs_tools_only_if_supported():
    m = get_model("anthropic/claude-haiku-5.5")
    tools = [{"type": "function", "function": {"name": "x"}}]
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        4096,
        "",
        tools=tools,
    )
    assert kw["tools"] == tools


def test_kwargs_stop_passes_through():
    m = get_model("openai/gpt-6-luna-pro")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        4096,
        "",
        stop=["</s>"],
    )
    assert kw["stop"] == ["</s>"]


# ---------- LLMError ----------


def test_llm_error_default_not_retryable():
    assert LLMError("boom").retryable is False


def test_llm_error_explicit_retryable():
    assert LLMError("boom", retryable=True).retryable is True


def test_context_length_error_is_llm_error():
    e = ContextLengthError("too long", retryable=False)
    assert isinstance(e, LLMError)
    assert e.retryable is False


def test_is_context_length_error_markers():
    assert is_context_length_error(Exception("prompt is too long"))
    assert is_context_length_error(Exception("maximum context length exceeded"))
    assert not is_context_length_error(Exception("rate limit exceeded"))


# ---------- _with_retry ----------


def test_with_retry_succeeds_after_retries():
    calls: list[int] = []

    async def fn() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise LLMError("429", retryable=True)
        return "ok"

    result = asyncio.run(_with_retry(fn, base_delay=0.001))
    assert result == "ok"
    assert len(calls) == 3


def test_with_retry_no_retry_on_non_retryable():
    calls: list[int] = []

    async def fn() -> str:
        calls.append(1)
        raise LLMError("400", retryable=False)

    with pytest.raises(LLMError):
        asyncio.run(_with_retry(fn, base_delay=0.001))
    assert len(calls) == 1


def test_with_retry_exhausts_attempts():
    calls: list[int] = []

    async def fn() -> str:
        calls.append(1)
        raise LLMError("429", retryable=True)

    with pytest.raises(LLMError):
        asyncio.run(_with_retry(fn, max_attempts=2, base_delay=0.001))
    assert len(calls) == 2
