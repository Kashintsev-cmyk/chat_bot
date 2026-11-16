"""Параметры запроса к модели (без sampling, reasoning только по выбору)."""

from __future__ import annotations

from chat_bot.llm import (
    _read_usage,
    build_request_kwargs,
    is_context_length_error,
)
from chat_bot.models import MODEL_IDS, REASONING_OFF, get_model


class _Usage:
    def __init__(self, **attrs: object) -> None:
        for key, value in attrs.items():
            setattr(self, key, value)


class _Response:
    def __init__(self, usage: object) -> None:
        self.usage = usage


def test_usage_read_with_direct_cost() -> None:
    resp = _Response(_Usage(prompt_tokens=120, completion_tokens=30, cost=0.5))
    assert _read_usage(resp) == (120, 30, 0.5)


def test_usage_cost_from_model_extra() -> None:
    usage = _Usage(prompt_tokens=10, completion_tokens=5)
    usage.model_extra = {"cost": 0.25}  # type: ignore[attr-defined]
    assert _read_usage(_Response(usage)) == (10, 5, 0.25)


def test_usage_missing_returns_zeros() -> None:
    assert _read_usage(_Response(None)) == (0, 0, None)


def test_no_sampling_params_sent() -> None:
    kwargs = build_request_kwargs(
        MODEL_IDS[0], [], max_tokens=100, reasoning_effort="low"
    )
    assert "temperature" not in kwargs
    assert "top_p" not in kwargs


def test_reasoning_omitted_when_off() -> None:
    kwargs = build_request_kwargs(
        MODEL_IDS[0], [], max_tokens=100, reasoning_effort=REASONING_OFF
    )
    assert "reasoning_effort" not in kwargs


def test_reasoning_sent_when_set() -> None:
    kwargs = build_request_kwargs(
        MODEL_IDS[2], [], max_tokens=100, reasoning_effort="max"
    )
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
