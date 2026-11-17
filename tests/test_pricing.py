"""Тарифы и оценка стоимости (×5 на всю ставку выше 100K input)."""

from __future__ import annotations

import pytest

from chat_bot.pricing import (
    LONG_CONTEXT_THRESHOLD,
    TARIFFS,
    estimate_cost,
    long_context_threshold,
)

HAIKU = "anthropic/claude-haiku-5.5"
DEEPSEEK = "deepseek/deepseek-v4-pro-0813"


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


# ---------- порог берётся из capabilities конкретной модели ----------


def test_deepseek_threshold_is_128k() -> None:
    """У DeepSeek порог 128K — глобальная константа 100K дала бы ×5 раньше срока."""
    assert long_context_threshold(DEEPSEEK) == 128_000


def test_claude_threshold_is_100k() -> None:
    assert long_context_threshold(HAIKU) == LONG_CONTEXT_THRESHOLD


def test_unknown_model_threshold_is_default() -> None:
    assert long_context_threshold("nope/unknown") == LONG_CONTEXT_THRESHOLD


def test_estimate_uses_registry_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """Порог берётся из реестра моделей, а не из глобальной константы.

    Тариф добавляем синтетический: из реальных моделей в TARIFFS только
    Claude (у всех порог 100K), а расхождение 100K/128K у DeepSeek видно
    лишь когда у модели с тарифом другой порог.
    """
    from chat_bot import models

    monkeypatch.setitem(
        models.MODELS,
        "test/deepseek-like",
        models.ModelInfo(
            id="test/deepseek-like",
            title="t",
            description="d",
            tier="fast",
            capabilities=models.ModelCapabilities(long_context_threshold=128_000),
        ),
    )
    monkeypatch.setitem(TARIFFS, "test/deepseek-like", TARIFFS[HAIKU])

    # 120K: выше 100K (Claude), но ниже 128K (эта модель)
    at_120k = estimate_cost("test/deepseek-like", 120_000, 0)
    assert at_120k == pytest.approx(120_000 * 10.55 / 1_000_000)
    # та же сумма для Claude-порога — уже ×5
    assert estimate_cost(HAIKU, 120_000, 0, threshold=100_000) == pytest.approx(
        120_000 * 10.55 / 1_000_000 * 5
    )


def test_explicit_threshold_overrides_registry() -> None:
    base = (150_000 * 10.55 + 0) / 1_000_000
    assert estimate_cost(HAIKU, 150_000, 0, threshold=1_000_000) == pytest.approx(base)
    assert estimate_cost(HAIKU, 150_000, 0, threshold=100_000) == pytest.approx(
        base * 5
    )


def test_threshold_edge_exclusive() -> None:
    """Ровно на пороге наценки нет, на токен выше — есть."""
    threshold = long_context_threshold(HAIKU)
    at = estimate_cost(HAIKU, threshold, 0)
    above = estimate_cost(HAIKU, threshold + 1, 0)
    assert at == pytest.approx(threshold * 10.55 / 1_000_000)
    assert above == pytest.approx((threshold + 1) * 10.55 / 1_000_000 * 5)
