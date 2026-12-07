"""N3: провайдер может ответить HTTP 200 с телом ошибки вместо ответа."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from chat_bot.llm import Completion, LLMClient, LLMError, _response_error


def _error_response() -> Any:
    """Так выглядит ответ RouterAI при провайдерской ошибке (проверено живьём)."""
    return SimpleNamespace(
        id=None,
        choices=None,
        usage=None,
        error={
            "message": "Invalid 'max_output_tokens': Expected a value >= 16",
            "code": 400,
            "metadata": {"provider_name": "OpenAI", "provider_error_code": "400"},
        },
    )


def _ok_response() -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ответ"))],
        usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2),
    )


class _FakeCreate:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls = 0
        self.last_kwargs: dict[str, Any] = {}

    async def create(self, **kwargs: Any) -> Any:
        self.calls += 1
        self.last_kwargs = kwargs
        return self.response


def _client_with(response: Any) -> tuple[LLMClient, _FakeCreate]:
    client = LLMClient(api_key="k", base_url="http://localhost:1")
    fake = _FakeCreate(response)
    client._client = SimpleNamespace(  # type: ignore[assignment]
        chat=SimpleNamespace(completions=fake),
        close=_noop,
    )
    return client, fake


async def _noop() -> None:
    return None


async def _complete(client: LLMClient) -> Any:
    return await client.complete(
        model="anthropic/claude-sonnet-5.5",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=64,
    )


# ---------- _response_error ----------


def test_response_error_reads_routaerai_body() -> None:
    text = _response_error(_error_response())
    assert text is not None
    assert "OpenAI" in text
    assert "max_output_tokens" in text


def test_response_error_none_for_normal_answer() -> None:
    assert _response_error(_ok_response()) is None


def test_response_error_none_for_empty_error() -> None:
    assert _response_error(SimpleNamespace(choices=[], error=None)) is None


def test_response_error_falls_back_to_model_extra() -> None:
    response = SimpleNamespace(model_extra={"error": {"message": "boom"}})
    assert _response_error(response) == "boom"


def test_response_error_handles_plain_string() -> None:
    assert _response_error(SimpleNamespace(error="upstream timeout")) == (
        "upstream timeout"
    )


# ---------- complete() ----------


@pytest.mark.asyncio
async def test_complete_passes_sticky_header_and_parses_cached_tokens() -> None:
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ответ"))],
        usage=SimpleNamespace(
            prompt_tokens=20,
            completion_tokens=2,
            prompt_tokens_details=SimpleNamespace(cached_tokens=12),
        ),
    )
    client, fake = _client_with(response)
    result = await client.complete(
        model="anthropic/claude-sonnet-5.5",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=64,
        session_id="session-123",
    )
    assert fake.last_kwargs["extra_headers"] == {"x-session-id": "session-123"}
    # top-level cache_control больше не отправляется: точка кэша ставится в
    # content последнего стабильного сообщения (см. test_cache_anchor.py).
    # Здесь стабильного префикса нет — одно сообщение user, якорь не ставится.
    assert "extra_body" not in fake.last_kwargs
    assert fake.last_kwargs["messages"][0]["content"] == "hi"
    assert result.cache_read_tokens == 12


# ---------- _read_usage: cache_write ----------


def test_read_usage_full_tuple() -> None:
    from chat_bot.llm import _read_usage

    response = SimpleNamespace(
        usage=SimpleNamespace(
            prompt_tokens=100,
            completion_tokens=20,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=7),
            prompt_tokens_details=SimpleNamespace(
                cached_tokens=40, cache_write_tokens=60
            ),
            cost=0.42,
        )
    )
    assert _read_usage(response) == (100, 20, 7, 40, 60, 0.42)


def test_read_usage_cache_write_in_model_extra() -> None:
    """RouterAI кладёт cache_write_tokens в prompt_tokens_details."""
    from chat_bot.llm import _read_usage

    response = SimpleNamespace(
        usage=SimpleNamespace(
            prompt_tokens=10,
            completion_tokens=1,
            prompt_tokens_details=SimpleNamespace(cache_write_tokens=999),
        )
    )
    assert _read_usage(response)[4] == 999


def test_read_usage_without_details_gives_zeros() -> None:
    from chat_bot.llm import _read_usage

    response = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=1)
    )
    assert _read_usage(response) == (10, 1, 0, 0, 0, None)


def test_read_usage_without_usage_gives_zeros() -> None:
    from chat_bot.llm import _read_usage

    assert _read_usage(SimpleNamespace()) == (0, 0, 0, 0, 0, None)


def test_completion_defaults_cache_write_to_zero() -> None:
    c = Completion(text="ok")
    assert c.cache_write_tokens == 0


@pytest.mark.asyncio
async def test_complete_non_anthropic_omits_cache_control() -> None:
    client, fake = _client_with(_ok_response())
    await client.complete(
        model="openai/gpt-6-luna",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=64,
    )
    assert "extra_body" not in fake.last_kwargs


@pytest.mark.asyncio
async def test_complete_without_session_omits_sticky_header() -> None:
    client, fake = _client_with(_ok_response())
    await _complete(client)
    assert fake.last_kwargs["extra_headers"] is None


@pytest.mark.asyncio
async def test_complete_raises_llm_error_on_error_body() -> None:
    client, _ = _client_with(_error_response())
    with pytest.raises(LLMError) as exc:
        await _complete(client)
    assert "max_output_tokens" in str(exc.value)
    assert exc.value.retryable is False


@pytest.mark.asyncio
async def test_error_body_is_not_retried() -> None:
    client, fake = _client_with(_error_response())
    with pytest.raises(LLMError):
        await _complete(client)
    assert fake.calls == 1, "ошибку в теле ответа повторять бессмысленно"


@pytest.mark.asyncio
async def test_complete_raises_on_empty_choices() -> None:
    client, _ = _client_with(SimpleNamespace(choices=[], usage=None))
    with pytest.raises(LLMError) as exc:
        await _complete(client)
    assert "choices" in str(exc.value)


@pytest.mark.asyncio
async def test_complete_raises_when_choices_missing() -> None:
    client, _ = _client_with(SimpleNamespace(usage=None))
    with pytest.raises(LLMError):
        await _complete(client)


@pytest.mark.asyncio
async def test_complete_normal_path_unaffected() -> None:
    client, _ = _client_with(_ok_response())
    result = await _complete(client)
    assert result.text == "ответ"
    assert result.input_tokens == 5


@pytest.mark.asyncio
async def test_complete_returns_normalized_tool_calls() -> None:
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content=None,
                    tool_calls=[
                        SimpleNamespace(
                            id="call-1",
                            function=SimpleNamespace(
                                name="read_file",
                                arguments='{"path":"README.md"}',
                            ),
                        )
                    ],
                )
            )
        ],
        usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2),
    )
    client, _ = _client_with(response)

    result = await _complete(client)

    assert result.tool_calls == (
        {
            "id": "call-1",
            "type": "function",
            "function": {
                "name": "read_file",
                "arguments": '{"path":"README.md"}',
            },
        },
    )


@pytest.mark.asyncio
async def test_empty_completion_logs_diagnostics_without_content() -> None:
    response = SimpleNamespace(
        id="resp-123",
        provider="OpenAI",
        choices=[
            SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(
                    content=" ",
                    tool_calls=[SimpleNamespace(id="tool-1")],
                    model_extra={"reasoning": "private reasoning"},
                ),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=10,
            completion_tokens=20,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=15),
            cost=0.25,
        ),
    )
    client, _ = _client_with(response)
    with patch("chat_bot.llm.logger") as log:
        result = await _complete(client)

    assert result.text == " "
    assert result.response_id == "resp-123"
    assert result.provider == "OpenAI"
    assert result.finish_reason == "length"
    assert log.warning.call_args.args[0].startswith("empty LLM content:")
    assert "private reasoning" not in repr(log.warning.call_args)
    assert "resp-123" in repr(log.warning.call_args)
    assert "0.25" in repr(log.warning.call_args)


@pytest.mark.asyncio
async def test_context_length_error_still_wins() -> None:
    """PTL-ошибка по-прежнему распознаётся в _call, до проверки тела."""
    from openai import BadRequestError

    exc = BadRequestError(
        "maximum context length exceeded",
        response=SimpleNamespace(  # type: ignore[arg-type]
            status_code=400,
            headers={},
            request=SimpleNamespace(method="POST", url="http://x"),
            text="maximum context length exceeded",
        ),
        body=None,
    )

    async def boom(**kwargs: Any) -> Any:
        raise exc

    client = LLMClient(api_key="k", base_url="http://localhost:1")
    client._client = SimpleNamespace(  # type: ignore[assignment]
        chat=SimpleNamespace(completions=SimpleNamespace(create=boom)),
        close=_noop,
    )
    from chat_bot.llm import ContextLengthError

    with pytest.raises(ContextLengthError):
        await _complete(client)


@pytest.mark.asyncio
async def test_unknown_exception_wrapped() -> None:
    async def boom(**kwargs: Any) -> Any:
        raise RuntimeError("что-то сломалось")

    client = LLMClient(api_key="k", base_url="http://localhost:1")
    client._client = SimpleNamespace(  # type: ignore[assignment]
        chat=SimpleNamespace(completions=SimpleNamespace(create=boom)),
        close=_noop,
    )
    with patch("chat_bot.llm.logger") as log, pytest.raises(LLMError):
        await _complete(client)
    assert log.warning.called
