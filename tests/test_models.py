from chat_bot.models import (
    MODEL_IDS,
    MODELS,
    TIERS,
    canonical_model_id,
    get_model,
    reasoning_levels_for,
)


def test_model_count():
    assert len(MODELS) == 9


def test_unique_ids():
    assert len(set(MODEL_IDS)) == len(MODEL_IDS)


def test_valid_tier():
    for m in MODELS.values():
        assert m.tier in TIERS


def test_legacy_model_ids_resolve_to_current_models():
    for legacy_id, model in (("openai/gpt-6-luna-pro", "openai/gpt-6-luna"),):
        assert canonical_model_id(legacy_id) == model
        assert get_model(legacy_id) is get_model(model)


def test_reasoning_capabilities_match_registry():
    for _model_id, model in MODELS.items():
        assert model.capabilities.reasoning
        assert "low" in model.capabilities.reasoning_levels
        assert model.capabilities.reasoning_levels[0] in ("none", "low")


# Результат пробы RouterAI 2026-12-18 (scripts/probe_reasoning.py): флаг
# reasoning_effort подтверждён поведением, а не метаданными провайдера.
_GRADING_BY_PROBE = {
    "deepseek/deepseek-v4.1-flash-1017": True,
    "openai/gpt-6-luna": True,
    "openai/gpt-6.2-sol": True,
    "anthropic/claude-fable-5.2": True,
    "anthropic/claude-haiku-5.5": True,
    "anthropic/claude-sonnet-5.5": True,
    "anthropic/claude-opus-5.5": True,
    "google/gemini-4-hydrogen": False,
    "google/gemini-4-neon": False,
}


def test_reasoning_grading_matches_probe():
    assert set(_GRADING_BY_PROBE) == set(MODELS)
    for model_id, expected in _GRADING_BY_PROBE.items():
        assert MODELS[model_id].capabilities.reasoning_grading is expected, model_id


def test_none_level_only_where_probe_confirmed_it():
    with_none = {
        mid for mid, m in MODELS.items() if "none" in m.capabilities.reasoning_levels
    }
    assert with_none == {"deepseek/deepseek-v4.1-flash-1017", "openai/gpt-6-luna"}


def test_reasoning_levels_for_hides_levels_without_grading():
    assert reasoning_levels_for("google/gemini-4-neon") == ()
    assert reasoning_levels_for("unknown/model") == ()
    assert "max" in reasoning_levels_for("anthropic/claude-sonnet-5.5")
    assert reasoning_levels_for("openai/gpt-6-luna")[0] == "none"


def test_deepseek_flash_no_file_no_web():
    m = MODELS["deepseek/deepseek-v4.1-flash-1017"]
    assert m.capabilities.vision
    assert not m.capabilities.file_input
    assert not m.capabilities.web_search


def test_sampling_controls_only_deepseek():
    for mid, m in MODELS.items():
        if mid.startswith("deepseek/"):
            assert "temperature" in m.capabilities.sampling_controls, mid
        else:
            assert not m.capabilities.sampling_controls, mid


def test_tier_a_distribution():
    counts = dict.fromkeys(TIERS, 0)
    for m in MODELS.values():
        counts[m.tier] += 1
    assert counts == {"fast": 3, "balanced": 4, "premium": 2}


def test_premium_models():
    premium = {m.id for m in MODELS.values() if m.tier == "premium"}
    assert premium == {"anthropic/claude-opus-5.5", "anthropic/claude-fable-5.2"}


def test_sol_pro_in_balanced():
    assert MODELS["openai/gpt-6.2-sol"].tier == "balanced"


def test_long_context_threshold_reasonable():
    for m in MODELS.values():
        assert m.capabilities.long_context_threshold > 0
        assert m.capabilities.long_context_threshold <= m.capabilities.context_window


def test_get_model_unknown():
    assert get_model("nope/nope") is None


def test_context_budget_reasonable():
    """Бюджет истории — положительный и не больше окна модели."""
    for m in MODELS.values():
        assert m.capabilities.context_budget > 0
        assert m.capabilities.context_budget <= m.capabilities.context_window


def test_context_budget_below_price_tier():
    """Триггер сжатия не должен срабатывать уже внутри дорогого тира.

    Проверяем только модели, у которых есть long-context тир в pricing
    (LONG_CONTEXT_TIERS). Для моделей без тира (DeepSeek, Sonnet, Opus)
    long_context_threshold не имеет смысла — бюджет может быть больше.
    """
    from chat_bot.pricing import long_context_tier

    for model, m in MODELS.items():
        if long_context_tier(model) is None:
            continue
        caps = m.capabilities
        assert caps.context_budget <= caps.long_context_threshold


def test_context_budget_differs_from_price_tier():
    """Бюджет — самостоятельная величина, а не доля от порога тира.

    Иначе модели без ценового тира (Sonnet/Opus/DeepSeek) сжимались бы
    на 25K/32K без всякой экономической причины.
    """
    budgets = {m.capabilities.context_budget for m in MODELS.values()}
    assert len(budgets) > 1
