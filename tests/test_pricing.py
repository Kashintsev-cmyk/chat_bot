"""Тарифы и оценка стоимости: тиры RouterAI по длине промпта + цена чтения кэша.

Числа — из живого API RouterAI (`/models` и `/models/{id}/endpoints`,
2026-11-21), в ₽ за 1M токенов. Тиры (`variable_pricings[].type ==
prompt-threshold`) у моделей разные:

- Claude Haiku 5.5 — порог 100K, вся ставка ×5;
- OpenAI GPT-6/6.1 — порог 272K, вся ставка ×2;
- Claude Sonnet/Opus 5.5 — тира нет, цена плоская;
- DeepSeek — тиров по длине промпта нет вообще (у него time-of-day,
  пиковая цена по времени суток), поэтому наценки за длину быть не должно.
"""

from __future__ import annotations

import pytest

from chat_bot.models import MODEL_IDS, MODELS, ModelCapabilities, ModelInfo
from chat_bot.pricing import (
    DEFAULT_CONTEXT_BUDGET,
    LONG_CONTEXT_THRESHOLD,
    LONG_CONTEXT_TIERS,
    TARIFFS,
    TIER_SAFETY_GAP,
    LongContextTier,
    compression_budget,
    estimate_cost,
    long_context_threshold,
    long_context_tier,
)

HAIKU = "anthropic/claude-haiku-5.5"
SONNET = "anthropic/claude-sonnet-5.5"
OPUS = "anthropic/claude-opus-5.5"
LUNA = "openai/gpt-6-luna"
TERRA = "openai/gpt-6.1-terra"
SOL = "openai/gpt-6.1-sol"
FLASH = "deepseek/deepseek-v4.1-flash-1017"
DEEPSEEK = "deepseek/deepseek-v4-pro-0813"

# Цены из API, ₽ за 1M токенов: (prompt, completion, cache_read).
API_PRICES: dict[str, tuple[float, float, float]] = {
    FLASH: (5.288997, 29.383318, 0.293833),
    HAIKU: (10.684843, 53.424215, 1.068484),
    LUNA: (10.684843, 53.424215, 1.068484),
    DEEPSEEK: (19.74559, 59.23677, 0.628269),
    "google/gemini-3.1-flash-lite": (26.988845, 161.93307, 2.6988845),
    "qwen/qwen3-coder": (32.386614, 107.95538, 10.795538),
    TERRA: (106.84843, 534.24215, 5.342422),
    SONNET: (213.69686, 1068.4843, 10.684843),
    SOL: (213.69686, 1068.4843, 10.684843),
    OPUS: (427.39372, 2136.9686, 21.369686),
}


# ---------- TARIFFS ----------


def test_every_registry_model_has_tariff() -> None:
    """Иначе футер молча теряет цену, когда RouterAI не прислал usage.cost."""
    from chat_bot.models import MODELS

    missing = [m for m in MODELS if m not in TARIFFS]
    assert missing == []


def test_tariffs_match_routerai() -> None:
    for model, (prompt, completion, cache_read) in API_PRICES.items():
        tariff = TARIFFS[model]
        assert tariff.input_price == pytest.approx(prompt)
        assert tariff.output_price == pytest.approx(completion)
        assert tariff.cache_read_price == pytest.approx(cache_read)


def test_all_tariffs_are_positive() -> None:
    for tariff in TARIFFS.values():
        assert tariff.input_price > 0
        assert tariff.output_price > 0
        assert tariff.cache_read_price > 0
        assert tariff.cache_read_price < tariff.input_price


# ---------- базовая арифметика ----------


def test_haiku_base_price() -> None:
    # Ниже порога 100K, чтобы не сработала наценка ×5.
    cost = estimate_cost(HAIKU, 100_000, 0)
    assert cost == pytest.approx(100_000 * 10.684843 / 1_000_000)


def test_output_price_applied() -> None:
    cost = estimate_cost(HAIKU, 0, 1_000_000)
    assert cost == pytest.approx(53.424215)


def test_no_factor_at_threshold() -> None:
    cost = estimate_cost(HAIKU, LONG_CONTEXT_THRESHOLD, 0)
    assert cost == pytest.approx(LONG_CONTEXT_THRESHOLD * 10.684843 / 1_000_000)


def test_factor_x5_applies_to_whole_rate() -> None:
    base = (150_000 * 10.684843 + 1_000 * 53.424215) / 1_000_000
    assert estimate_cost(HAIKU, 150_000, 1_000) == pytest.approx(base * 5)


def test_unknown_model_has_no_cost() -> None:
    assert estimate_cost("anthropic/unknown-model", 1, 1) is None


def test_opus_has_tariff() -> None:
    assert estimate_cost(OPUS, 1_000, 1_000) == pytest.approx(
        (1_000 * 427.39372 + 1_000 * 2136.9686) / 1_000_000
    )


# ---------- тиры: порог и множитель РАЗНЫЕ у моделей ----------


def test_haiku_tier_is_100k_x5() -> None:
    tier = long_context_tier(HAIKU)
    assert tier is not None
    assert (tier.threshold, tier.factor) == (100_000, 5.0)


def test_openai_tier_is_272k_x2() -> None:
    """RouterAI: y OpenAI порог 272K и ×2, а не 100K ×5 как у Claude Haiku."""
    for model in (LUNA, TERRA, SOL):
        tier = long_context_tier(model)
        assert tier is not None
        assert (tier.threshold, tier.factor) == (272_000, 2.0)


def test_claude_sonnet_and_opus_have_no_tier() -> None:
    assert long_context_tier(SONNET) is None
    assert long_context_tier(OPUS) is None


def test_deepseek_has_no_length_tier() -> None:
    """У DeepSeek тир time-of-day (по времени суток), длины промпта он не касается."""
    assert long_context_tier(FLASH) is None
    assert long_context_tier(DEEPSEEK) is None


def test_openai_no_surcharge_below_272k() -> None:
    cost = estimate_cost(SOL, 200_000, 0)
    assert cost == pytest.approx(200_000 * 213.69686 / 1_000_000)


def test_openai_surcharge_x2_above_272k() -> None:
    base = 300_000 * 213.69686 / 1_000_000
    assert estimate_cost(SOL, 300_000, 0) == pytest.approx(base * 2)


def test_openai_tier_edge_exclusive() -> None:
    at = estimate_cost(LUNA, 272_000, 0)
    above = estimate_cost(LUNA, 272_001, 0)
    assert at == pytest.approx(272_000 * 10.684843 / 1_000_000)
    assert above == pytest.approx(272_001 * 10.684843 / 1_000_000 * 2)


def test_claude_sonnet_stays_flat_far_above_threshold() -> None:
    """У Sonnet тира нет: 500K input не должен давать наценку."""
    cost = estimate_cost(SONNET, 500_000, 0)
    assert cost == pytest.approx(500_000 * 213.69686 / 1_000_000)


def test_deepseek_stays_flat_above_128k() -> None:
    """Раньше здесь ошибочно применялось ×5 по порогу 128K."""
    cost = estimate_cost(DEEPSEEK, 400_000, 0)
    assert cost == pytest.approx(400_000 * 19.74559 / 1_000_000)


# ---------- чтение из префиксного кэша ----------


def test_cache_read_tokens_discounted() -> None:
    """Кэш тарифицируется отдельно (у Haiku ₽1.07 вместо ₽10.68)."""
    cost = estimate_cost(HAIKU, 100_000, 0, cache_read_tokens=80_000)
    expected = (20_000 * 10.684843 + 80_000 * 1.068484) / 1_000_000
    assert cost == pytest.approx(expected)


def test_cache_read_default_keeps_full_price() -> None:
    assert estimate_cost(HAIKU, 1_000, 0) == estimate_cost(
        HAIKU, 1_000, 0, cache_read_tokens=0
    )


def test_cache_read_clamped_to_input() -> None:
    """Больше, чем input, прочитать нельзя — иначе стоимость уйдёт в минус."""
    cost = estimate_cost(HAIKU, 1_000, 0, cache_read_tokens=5_000)
    assert cost == pytest.approx(1_000 * 1.068484 / 1_000_000)


def test_cache_read_applies_tier_factor_too() -> None:
    """Наценка тира умножает ВСЮ ставку, включая кэш."""
    base = (150_000 * 10.684843 + 1_000 * 53.424215) / 1_000_000
    assert estimate_cost(
        HAIKU, 150_000, 1_000, cache_read_tokens=100_000
    ) == pytest.approx(
        ((50_000 * 10.684843 + 100_000 * 1.068484 + 1_000 * 53.424215) / 1_000_000) * 5
    )
    assert base  # sanity: база без кэша посчитана


# ---------- порог из реестра моделей (для сжатия) ----------


def test_deepseek_threshold_is_128k() -> None:
    """У DeepSeek порог сжатия 128K — глобальная константа 100K дала бы раньше."""
    assert long_context_threshold(DEEPSEEK) == 128_000


def test_claude_threshold_is_100k() -> None:
    assert long_context_threshold(HAIKU) == LONG_CONTEXT_THRESHOLD


def test_openai_threshold_matches_price_tier() -> None:
    """Порог сжатия не должен срабатывать раньше реального тира удорожания."""
    for model in (LUNA, TERRA, SOL):
        assert long_context_threshold(model) == 272_000


def test_unknown_model_threshold_is_default() -> None:
    assert long_context_threshold("nope/unknown") == LONG_CONTEXT_THRESHOLD


def test_explicit_threshold_overrides_registry() -> None:
    base = 150_000 * 10.684843 / 1_000_000
    assert estimate_cost(HAIKU, 150_000, 0, threshold=1_000_000) == pytest.approx(base)
    assert estimate_cost(HAIKU, 150_000, 0, threshold=100_000) == pytest.approx(
        base * 5
    )


def test_explicit_threshold_can_disable_tier() -> None:
    """Явный порог выше длины промпта — наценки нет, множитель модели не мешает."""
    assert estimate_cost(SOL, 300_000, 0, threshold=1_000_000) == pytest.approx(
        300_000 * 213.69686 / 1_000_000
    )


def test_threshold_edge_exclusive() -> None:
    """Ровно на пороге наценки нет, на токен выше — есть."""
    threshold = long_context_threshold(HAIKU)
    at = estimate_cost(HAIKU, threshold, 0)
    above = estimate_cost(HAIKU, threshold + 1, 0)
    assert at == pytest.approx(threshold * 10.684843 / 1_000_000)
    assert above == pytest.approx((threshold + 1) * 10.684843 / 1_000_000 * 5)


# ---------- бюджет сжатия (сколько держим в истории) ----------


def test_compression_budget_positive_for_every_model() -> None:
    for model in MODEL_IDS:
        assert compression_budget(model) > 0


def test_compression_budget_never_reaches_price_tier() -> None:
    """Триггер сжатия срабатывает ДО тира: наценка за длину не включается."""
    for model in MODEL_IDS:
        tier = long_context_tier(model)
        if tier is None:
            continue
        assert compression_budget(model) <= tier.threshold - TIER_SAFETY_GAP


def test_compression_budget_equals_context_budget_without_tier() -> None:
    """Модель без ценового тира — бюджет берётся из реестра как есть."""
    for model in (FLASH, DEEPSEEK, SONNET, OPUS):
        assert long_context_tier(model) is None
        assert compression_budget(model) == MODELS[model].capabilities.context_budget


def test_compression_budget_matches_cost_optimum() -> None:
    """Бюджет = context_budget, зажатый ниже тира (если тир есть).

    Для моделей без long-context тира (DeepSeek, Sonnet, Opus) бюджет
    равен context_budget как есть — сжимать раньше незачем.
    Для моделей с тиром — min(context_budget, threshold - TIER_SAFETY_GAP),
    чтобы триггер сработал до наценки.
    """
    for model in TARIFFS:
        caps = MODELS[model].capabilities
        tier = long_context_tier(model)
        if tier is None:
            expected = caps.context_budget
        else:
            expected = min(caps.context_budget, tier.threshold - TIER_SAFETY_GAP)
        assert compression_budget(model) == expected, model


def test_compression_budget_unknown_model_is_default() -> None:
    assert compression_budget("nope/unknown") == DEFAULT_CONTEXT_BUDGET


def test_tier_gap_caps_oversized_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Бюджет больше тира — зазор опускает его ниже порога наценки.

    На текущих числах (45-70K против тира 100K/272K) зазор не срабатывает,
    но он обязан работать: реестр моделей обновляется снаружи (каталог
    RouterAI), и тогда context_budget может оказаться выше тира.
    """
    huge = ModelInfo(
        id="test/huge-budget",
        title="huge",
        description="",
        tier="balanced",
        capabilities=ModelCapabilities(context_budget=500_000),
    )
    monkeypatch.setitem(MODELS, huge.id, huge)
    monkeypatch.setitem(
        LONG_CONTEXT_TIERS,
        huge.id,
        LongContextTier(threshold=272_000, input_factor=2.0),
    )
    assert compression_budget(huge.id) == 272_000 - TIER_SAFETY_GAP


def test_tier_safety_gap_absorbs_estimate_error() -> None:
    """Зазор покрывает недооценку эвристики (estimate_tokens врёт до 30%)."""
    assert TIER_SAFETY_GAP >= LONG_CONTEXT_THRESHOLD * 0.2
