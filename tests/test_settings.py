from chat_bot.models import get_model
from chat_bot.settings import UserSettings


def _settings(model_id: str, **kw) -> UserSettings:
    return UserSettings(model=model_id, **kw)


def test_clamp_invalid_reasoning_resets_to_first_level():
    # DeepSeek — единственная модель с реальной градацией reasoning_effort
    # (endpoints 2026-11-21: 11/49 у flash, 1/20 у pro; у Claude/GPT — 0/N).
    m = get_model("deepseek/deepseek-v4.1-flash-1017")
    assert m is not None
    s = _settings(m.id, reasoning_effort="supermax")
    s.clamp_to_model(m)
    assert s.reasoning_effort == "low"


def test_clamp_keeps_reasoning_on_for_models_with_none():
    """Невалидный уровень у Luna становится low, а не none (none отключил бы думание)."""
    m = get_model("openai/gpt-6-luna")
    assert m is not None
    assert m.capabilities.reasoning_levels[0] == "none"
    s = _settings(m.id, reasoning_effort="")
    s.clamp_to_model(m)
    assert s.reasoning_effort == "low"


def test_clamp_reasoning_cleared_when_no_grading():
    """У Gemini reasoning есть, а градация не применяется — уровень сбрасывается."""
    m = get_model("google/gemini-4-neon")
    assert m is not None
    assert m.capabilities.reasoning is True
    assert m.capabilities.reasoning_effort is False
    s = _settings(m.id, reasoning_effort="xhigh")
    s.clamp_to_model(m)
    assert s.reasoning_effort == ""


def test_clamp_valid_reasoning_unchanged():
    m = get_model("deepseek/deepseek-v4.1-flash-1017")
    assert m is not None
    s = _settings(m.id, reasoning_effort="xhigh")
    s.clamp_to_model(m)
    assert s.reasoning_effort == "xhigh"


def test_clamp_model_without_reasoning():
    m = get_model("deepseek/deepseek-v4.1-flash-1017")
    assert m is not None
    # DeepSeek Pro reasoning поддерживает (probe подтвердил), но проверим
    # механику: если бы caps.reasoning был False — сброс в "".
    m_no_reason = type(m)(
        id=m.id,
        title=m.title,
        description=m.description,
        tier=m.tier,
        capabilities=type(m.capabilities)(),  # все дефолты, reasoning_levels=()
    )
    s = _settings(m.id, reasoning_effort="high")
    s.clamp_to_model(m_no_reason)
    assert s.reasoning_effort == ""


def test_clamp_max_tokens_to_model_cap():
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    s = _settings(m.id, max_tokens=999_999)
    s.clamp_to_model(m)
    assert s.max_tokens <= m.capabilities.max_output_tokens
    assert s.max_tokens == m.capabilities.max_output_tokens


def test_clamp_preserves_valid_choice():
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    s = _settings(m.id, max_tokens=2048)
    s.clamp_to_model(m)
    assert s.max_tokens == 2048


def test_clamp_keeps_zero_as_max():
    """0 — «максимум модели»: clamp_to_model не должен его подменять."""
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    s = _settings(m.id, max_tokens=0)
    s.clamp_to_model(m)
    assert s.max_tokens == 0


def test_clamp_all_models_idempotent():
    for mid in (
        "anthropic/claude-haiku-5.5",
        "anthropic/claude-sonnet-5.5",
        "anthropic/claude-opus-5.5",
        "deepseek/deepseek-v4.1-flash-1017",
        "anthropic/claude-fable-5.2",
        "openai/gpt-6-luna",
        "google/gemini-4-hydrogen",
        "openai/gpt-6.2-sol",
        "google/gemini-4-neon",
    ):
        m = get_model(mid)
        assert m is not None
        s = _settings(mid, reasoning_effort="", max_tokens=16384)
        s.clamp_to_model(m)
        first = (s.reasoning_effort, s.max_tokens)
        s.clamp_to_model(m)
        assert (s.reasoning_effort, s.max_tokens) == first, mid


def test_clamp_disables_web_search_on_model_without_it():
    """У DeepSeek поиска нет — тумблер обязан сброситься, иначе 400 от провайдера."""
    m = get_model("deepseek/deepseek-v4.1-flash-1017")
    assert m is not None
    s = _settings(m.id, web_search=True)
    s.clamp_to_model(m)
    assert s.web_search is False


def test_clamp_keeps_web_search_on_capable_model():
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    s = _settings(m.id, web_search=True)
    s.clamp_to_model(m)
    assert s.web_search is True


def test_reset_restores_web_search_default():
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    defaults = _settings(m.id)
    s = _settings(m.id, web_search=True)
    s.reset_to(defaults)
    assert s.web_search is False
