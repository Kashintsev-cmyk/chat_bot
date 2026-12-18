import asyncio
from typing import Any, cast

import pytest

from chat_bot.llm import (
    ContextLengthError,
    LLMError,
    _with_retry,
    build_request_kwargs,
    is_context_length_error,
)
from chat_bot.models import ModelInfo, get_model


def _model(model_id: str) -> ModelInfo:
    """Модель из реестра; в тестах неизвестный id — ошибка, а не None."""
    m = get_model(model_id)
    assert m is not None, model_id
    return m


# ---------- build_request_kwargs ----------


def test_kwargs_claude_no_sampling():
    m = _model("anthropic/claude-haiku-5.5")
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
    # Проба 2026-12-18: у Haiku уровень применяется (растёт текст рассуждения),
    # поэтому параметр уходит, хотя endpoints показывали 0/5.
    assert kw["reasoning_effort"] == "medium"
    assert kw["max_tokens"] == 4096


def test_kwargs_reasoning_effort_gated_by_capability():
    """Параметр уходит только при caps.reasoning_effort=True (11/49 у flash)."""
    m = _model("deepseek/deepseek-v4.1-flash-1017")
    assert m.capabilities.reasoning_effort is True
    kw = build_request_kwargs(m, [{"role": "user", "content": "hi"}], 4096, "medium")
    assert kw["reasoning_effort"] == "medium"

    gemini = _model("google/gemini-4-hydrogen")
    assert gemini.capabilities.reasoning is True  # reasoning есть
    assert gemini.capabilities.reasoning_effort is False  # а градация не применяется
    kw = build_request_kwargs(
        gemini, [{"role": "user", "content": "hi"}], 4096, "medium"
    )
    assert "reasoning_effort" not in kw


def test_kwargs_none_level_only_for_models_that_accept_it():
    luna = _model("openai/gpt-6-luna")
    kw = build_request_kwargs(luna, [{"role": "user", "content": "hi"}], 4096, "none")
    assert kw["reasoning_effort"] == "none"

    sol = _model("openai/gpt-6.2-sol")  # провайдер отклоняет none (проба)
    kw = build_request_kwargs(sol, [{"role": "user", "content": "hi"}], 4096, "none")
    assert "reasoning_effort" not in kw


def test_kwargs_deepseek_keeps_sampling():
    m = _model("deepseek/deepseek-v4.1-flash-1017")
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
    m = _model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        4096,
        "supermax",
    )
    assert "reasoning_effort" not in kw


def test_kwargs_empty_reasoning_dropped():
    m = _model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        4096,
        "",
    )
    assert "reasoning_effort" not in kw


def test_kwargs_max_tokens_clamped():
    m = _model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        999_999,
        "",
    )
    assert kw["max_tokens"] == m.capabilities.max_output_tokens


def test_kwargs_max_tokens_zero_uses_cap():
    """max_tokens=0 — «максимум модели»: в запрос уходит потолок из capabilities."""
    m = _model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        0,
        "",
    )
    assert kw["max_tokens"] == m.capabilities.max_output_tokens


def test_kwargs_tools_only_if_supported():
    m = _model("anthropic/claude-haiku-5.5")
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
    m = _model("openai/gpt-6-luna")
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


# ---------- web search (plugins через extra_body) ----------


def test_web_search_goes_to_extra_body():
    """plugins — расширение RouterAI, SDK не знает его в top-level kwargs.

    В top-level `AsyncCompletions.create` падает с
    `TypeError: unexpected keyword argument 'plugins'`, поэтому только
    через extra_body.
    """
    m = _model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m, [{"role": "user", "content": "hi"}], 4096, web_search=True
    )
    assert "plugins" not in kw
    assert kw["extra_body"]["plugins"] == [
        {"id": "web", "engine": "exa", "max_results": 5}
    ]


def test_web_search_off_no_plugins():
    m = _model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(m, [{"role": "user", "content": "hi"}], 4096)
    assert "extra_body" not in kw


def test_web_search_requires_model_capability():
    """У DeepSeek поиска нет вовсе — плагин не отправляем (был бы 400)."""
    m = _model("deepseek/deepseek-v4.1-flash-1017")
    assert m.capabilities.web_search is False
    kw = build_request_kwargs(
        m, [{"role": "user", "content": "hi"}], 4096, web_search=True
    )
    assert "extra_body" not in kw


def test_web_search_engine_and_limit_are_configurable():
    m = _model("anthropic/claude-haiku-5.5")
    kw = build_request_kwargs(
        m,
        [{"role": "user", "content": "hi"}],
        4096,
        web_search=True,
        web_search_engine="native",
        web_search_max_results=3,
    )
    assert kw["extra_body"]["plugins"][0]["engine"] == "native"
    assert kw["extra_body"]["plugins"][0]["max_results"] == 3


# ---------- источники (url_citation) ----------


def _response_with_annotations(annotations):
    from types import SimpleNamespace

    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(annotations=annotations))]
    )


def test_extract_sources_reads_url_citation():
    from chat_bot.llm import _extract_sources

    sources = _extract_sources(
        _response_with_annotations(
            [
                {"type": "url_citation", "url_citation": {"url": "u1", "title": "T1"}},
                {"type": "url_citation", "url_citation": {"url": "u2"}},
            ]
        )
    )
    assert sources == ({"url": "u1", "title": "T1"}, {"url": "u2", "title": "u2"})


def test_extract_sources_ignores_other_annotation_types():
    from chat_bot.llm import _extract_sources

    sources = _extract_sources(
        _response_with_annotations(
            [{"type": "file_citation", "url_citation": {"url": "u"}}]
        )
    )
    assert sources == ()


def test_extract_sources_deduplicates_and_survives_missing():
    from chat_bot.llm import _extract_sources

    dup = {"type": "url_citation", "url_citation": {"url": "same", "title": "T"}}
    assert _extract_sources(_response_with_annotations([dup, dup])) == (
        {"url": "same", "title": "T"},
    )
    assert _extract_sources(_response_with_annotations(None)) == ()
    assert _extract_sources(_response_with_annotations([])) == ()


@pytest.mark.asyncio
async def test_upload_file_sets_expiry() -> None:
    from types import SimpleNamespace

    from chat_bot.llm import LLMClient

    captured = {}

    class FakeFiles:
        async def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(id="rai_file_test")

    client = LLMClient.__new__(LLMClient)
    client._client = cast(Any, SimpleNamespace(files=FakeFiles()))

    file_id = await client.upload_file("report.pdf", b"%PDF-test", "application/pdf")

    assert file_id == "rai_file_test"
    assert captured["expires_after"] == {
        "anchor": "created_at",
        "seconds": 86_400,
    }
