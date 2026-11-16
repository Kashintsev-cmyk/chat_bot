"""Тексты и клавиатуры меню настроек."""

from __future__ import annotations

from chat_bot import keyboards as kb
from chat_bot.models import MODELS, get_model
from chat_bot.settings import UserSettings


def _buttons(markup: object) -> list[str]:
    rows = markup.inline_keyboard  # type: ignore[attr-defined]
    return [b.callback_data for row in rows for b in row]


def test_model_callbacks_fit_telegram_limit() -> None:
    for idx in range(len(MODELS)):
        assert len(f"{kb.CB_MODEL}{idx}".encode()) <= 64
        assert len(f"{kb.CB_MODEL_CARD}{idx}".encode()) <= 64


def test_all_callbacks_fit_telegram_limit() -> None:
    markups = [
        kb.main_menu_keyboard(),
        kb.models_keyboard(MODELS[0].id),
        kb.tokens_keyboard(4096),
        kb.compression_keyboard(UserSettings(model=MODELS[0].id)),
        kb.system_keyboard(),
        kb.reset_confirm_keyboard(),
    ]
    for markup in markups:
        for data in _buttons(markup):
            assert len(data.encode()) <= 64, data


def test_models_keyboard_marks_current() -> None:
    markup = kb.models_keyboard(MODELS[1].id)
    titles = [b.text for row in markup.inline_keyboard for b in row]
    assert any(t.startswith("✅") and MODELS[1].title in t for t in titles)


def test_reasoning_keyboard_lists_levels() -> None:
    info = get_model(MODELS[0].id)
    assert info is not None
    markup = kb.reasoning_keyboard("none", info.capabilities.reasoning_levels)
    data = _buttons(markup)
    for level in info.capabilities.reasoning_levels:
        assert f"{kb.CB_REASONING_SET}{level}" in data


def test_settings_text_shows_values() -> None:
    settings = UserSettings(model=MODELS[2].id, max_tokens=8192, keep_recent=8)
    text = kb.settings_text(settings, get_model(MODELS[2].id), history=5)
    assert "Claude Opus 5.5" in text
    assert "8192" in text
    assert "<b>5</b> сообщ" in text
