from chat_bot.keyboards import (
    CB_NOOP,
    main_menu_keyboard,
    model_card_text,
    models_keyboard,
    settings_text,
    tokens_keyboard,
)
from chat_bot.models import get_model
from chat_bot.settings import UserSettings


def _flat_rows(kb):
    return [[btn.text for btn in row] for row in kb.inline_keyboard]


def test_main_menu_has_reasoning_for_claude():
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    rows = _flat_rows(main_menu_keyboard(m))
    assert any("Reasoning" in t for row in rows for t in row)


def test_main_menu_always_has_max_tokens():
    for mid in (
        "anthropic/claude-haiku-5.5",
        "deepseek/deepseek-v4-pro-0813",
    ):
        m = get_model(mid)
        assert m is not None
        rows = _flat_rows(main_menu_keyboard(m))
        assert any("Max tokens" in t for row in rows for t in row), mid


def test_main_menu_none_still_renders():
    rows = _flat_rows(main_menu_keyboard(None))
    assert len(rows) > 0


def test_models_keyboard_has_tier_headers():
    rows = _flat_rows(models_keyboard("anthropic/claude-haiku-5.5"))
    headers = [t for row in rows for t in row if t.startswith(("🚀", "⚖️", "💎"))]
    assert len(headers) == 3


def test_models_keyboard_headers_are_noop():
    kb = models_keyboard("anthropic/claude-haiku-5.5")
    for row in kb.inline_keyboard:
        if row[0].text.startswith(("🚀", "⚖️", "💎")):
            assert row[0].callback_data == CB_NOOP


def test_model_card_shows_badges():
    m = get_model("deepseek/deepseek-v4-pro-0813")
    assert m is not None
    text = model_card_text(m, is_current=False)
    assert "🔧 tools" in text
    assert "👁 vision" not in text  # text-only модель


def test_tokens_keyboard_clamped_by_limit():
    kb = tokens_keyboard(current=4096, limit=8192)
    values = [
        int(btn.callback_data.split(":")[-1])
        for row in kb.inline_keyboard
        for btn in row
        if btn.callback_data and btn.callback_data.startswith("st:tokens:")
    ]
    assert max(values) <= 8192
    assert all(v in (1024, 2048, 4096, 8192) for v in values)


def test_settings_text_hides_reasoning_when_unsupported():
    m = get_model("deepseek/deepseek-v4-pro-0813")
    assert m is not None
    m_no = type(m)(
        id=m.id,
        title=m.title,
        description=m.description,
        tier=m.tier,
        capabilities=type(m.capabilities)(),
    )
    s = UserSettings(model=m.id, reasoning_effort="", max_tokens=2048)
    text = settings_text(s, m_no, history=3)
    assert "Reasoning" not in text
