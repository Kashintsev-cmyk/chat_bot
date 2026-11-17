"""N3: провайдер может ответить HTTP 200 с телом ошибки вместо ответа."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from chat_bot.llm import LLMClient, LLMError, _response_error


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

    async def create(self, **kwargs: Any) -> Any:
        self.calls += 1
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
async def test_context_length_error_still_wins() -> None:
    """PTL-ошибка по-прежнему распознаётся в _call, до проверки тела."""
    from openai import BadRequestError

    exc = BadRequestError(
        "maximum context length exceeded",
        response=SimpleNamespace(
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
