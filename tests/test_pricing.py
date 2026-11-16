"""Тарифы и оценка стоимости (×5 на всю ставку выше 100K input)."""

from __future__ import annotations

import pytest

from chat_bot.pricing import LONG_CONTEXT_THRESHOLD, TARIFFS, estimate_cost

HAIKU = "anthropic/claude-haiku-5.5"


def test_haiku_base_price() -> None:
    # Ниже порога 100K, чтобы не сработала наценка ×5.
    cost = estimate_cost(HAIKU, 100_000, 0)
    assert cost == pytest.approx(100_000 * 10.55 / 1_000_000)


def test_output_price_applied() -> None:
    cost = estimate_cost(HAIKU, 0, 1_000_000)
    assert cost == pytest.approx(52.73)


def test_no_factor_at_threshold() -> None:
    cost = estimate_cost(HAIKU, LONG_CONTEXT_THRESHOLD, 0)
    assert cost == pytest.approx(LONG_CONTEXT_THRESHOLD * 10.55 / 1_000_000)


def test_factor_x5_applies_to_whole_rate() -> None:
    base = (150_000 * 10.55 + 1_000 * 52.73) / 1_000_000
    assert estimate_cost(HAIKU, 150_000, 1_000) == pytest.approx(base * 5)


def test_unknown_model_has_no_cost() -> None:
    assert estimate_cost("anthropic/unknown-model", 1, 1) is None


def test_opus_has_tariff() -> None:
    assert estimate_cost("anthropic/claude-opus-5.5", 1_000, 1_000) == pytest.approx(
        (1_000 * 427.19 + 1_000 * 2135.94) / 1_000_000
    )


def test_all_tariffs_are_positive() -> None:
    for tariff in TARIFFS.values():
        assert tariff.input_price > 0
        assert tariff.output_price > 0
