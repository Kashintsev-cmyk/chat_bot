"""Параметры запроса к модели (без sampling, reasoning только по выбору)."""

from __future__ import annotations

from chat_bot.llm import build_request_kwargs, is_context_length_error
from chat_bot.models import MODEL_IDS, REASONING_OFF, get_model


def test_no_sampling_params_sent() -> None:
    kwargs = build_request_kwargs(MODEL_IDS[0], [], max_tokens=100, reasoning_effort="low")
    assert "temperature" not in kwargs
    assert "top_p" not in kwargs


def test_reasoning_omitted_when_off() -> None:
    kwargs = build_request_kwargs(
        MODEL_IDS[0], [], max_tokens=100, reasoning_effort=REASONING_OFF
    )
    assert "reasoning_effort" not in kwargs


def test_reasoning_sent_when_set() -> None:
    kwargs = build_request_kwargs(MODEL_IDS[2], [], max_tokens=100, reasoning_effort="max")
    assert kwargs["reasoning_effort"] == "max"
    assert kwargs["max_tokens"] == 100
    assert kwargs["model"] == MODEL_IDS[2]


def test_all_models_support_claude_reasoning_levels() -> None:
    for model_id in MODEL_IDS:
        info = get_model(model_id)
        assert info is not None
        assert info.capabilities.reasoning_levels == (
            "none",
            "low",
            "medium",
            "high",
            "max",
        )


def test_context_length_detection() -> None:
    assert is_context_length_error(Exception("maximum context length is 200000"))
    assert not is_context_length_error(Exception("invalid api key"))
