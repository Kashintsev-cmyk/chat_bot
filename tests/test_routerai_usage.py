"""Проверки разбора точной статистики RouterAI."""

from __future__ import annotations

import pytest

from chat_bot.routerai_usage import parse_generation

GENERATION_ID = "rai-test-generation"


def test_parse_generation_usage() -> None:
    result = parse_generation(
        {
            "data": {
                "id": GENERATION_ID,
                "session_id": "49575e3b",
                "total_cost": 0.3705718210584,
                "usage": {
                    "input_tokens": 327,
                    "input_cached_tokens": 140704,
                    "output_tokens": 4050,
                    "output_reasoning_tokens": 0,
                },
            }
        },
        GENERATION_ID,
    )

    assert result.session_id == "49575e3b"
    assert result.input_tokens == 327
    assert result.cached_input_tokens == 140704
    assert result.output_tokens == 4050
    assert result.cost == pytest.approx(0.3705718210584)


def test_generation_id_mismatch_is_rejected() -> None:
    with pytest.raises(ValueError, match="не совпадает"):
        parse_generation({"data": {"id": "other"}}, GENERATION_ID)


def test_malformed_usage_is_rejected() -> None:
    payload = {
        "data": {
            "id": GENERATION_ID,
            "session_id": "49575e3b",
            "total_cost": 0.1,
            "usage": {"input_tokens": -1, "output_tokens": 1},
        }
    }

    with pytest.raises(ValueError, match="usage.input_tokens"):
        parse_generation(payload, GENERATION_ID)
