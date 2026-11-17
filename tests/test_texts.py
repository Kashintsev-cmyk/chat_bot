"""F3: описание бота, /start, /help и стартовое меню согласованы с кодом."""

from __future__ import annotations

from pathlib import Path

from chat_bot import keyboards as kb
from chat_bot import texts
from chat_bot.models import MODELS, TIER_TITLES, TIERS

BOT_PY = Path(__file__).resolve().parent.parent / "chat_bot" / "bot.py"


def _bot_source() -> str:
    return BOT_PY.read_text(encoding="utf-8")


def _flat(kb_markup) -> list[str]:
    return [btn.text for row in kb_markup.inline_keyboard for btn in row]


def _callbacks(kb_markup) -> list[str]:
    return [
        btn.callback_data
        for row in kb_markup.inline_keyboard
        for btn in row
        if btn.callback_data
    ]


# ---------- лимиты Bot API ----------


def test_short_description_fits_limit() -> None:
    assert len(texts.SHORT_DESCRIPTION) <= texts.SHORT_DESCRIPTION_LIMIT


def test_description_fits_limit() -> None:
    assert len(texts.DESCRIPTION) <= texts.DESCRIPTION_LIMIT


def test_start_and_help_fit_telegram_message_limit() -> None:
    """Стартовое сообщение уходит без разбиения — обязано влезть в 4096."""
    assert len(texts.start_text("Claude Sonnet 5.5", 40)) < 4096
    assert len(texts.HELP_TEXT) < 4096
    assert len(texts.about_text()) < 4096


# ---------- содержание ----------


def test_description_mentions_every_model_family() -> None:
    desc = texts.DESCRIPTION
    for needle in ("Claude", "GPT-6", "DeepSeek", "RouterAI"):
        assert needle in desc, needle


def test_description_mentions_capabilities() -> None:
    desc = texts.DESCRIPTION
    for needle in ("фото", "PDF", "DOCX", "/settings"):
        assert needle in desc, needle


def test_help_lists_all_registered_commands() -> None:
    """Каждая команда из set_my_commands описана в /help."""
    src = _bot_source()
    import re

    commands = set(re.findall(r'BotCommand\(command="([a-z_]+)"', src))
    for cmd in commands:
        assert f"/{cmd}" in texts.HELP_TEXT, cmd


def test_about_lists_all_tiers_and_models() -> None:
    """Список моделей в «Что умею» собран из реестра, а не хардкодом."""
    about = texts.about_text()
    for model in MODELS.values():
        assert model.title in about, model.title
    # Каждая группа подписана TIER_TITLES — проверяем по префиксу-эмодзи.
    for tier in TIERS:
        assert TIER_TITLES[tier].split()[0] in about, tier


def test_start_text_shows_current_model_and_history() -> None:
    text = texts.start_text("Claude Haiku 5.5", 7)
    assert "Claude Haiku 5.5" in text
    assert "7" in text
    assert "/settings" in text


def test_start_text_greets_by_name() -> None:
    assert "Привет, Иван!" in texts.start_text("Claude Haiku 5.5", 0, "Иван")


def test_start_text_without_name_has_neutral_greeting() -> None:
    for name in (None, "", "   "):
        text = texts.start_text("Claude Haiku 5.5", 0, name)
        assert "Привет!" in text
        assert "Привет, !" not in text


def test_start_text_escapes_user_name() -> None:
    assert "&lt;b&gt;" in texts.start_text("Claude Haiku 5.5", 0, "<b>")


def test_start_handler_passes_user_name() -> None:
    src = _bot_source()
    start = src[src.index("async def on_start") :]
    start = start[: start.index("async def on_settings")]
    assert "from_user.first_name" in start


# ---------- стартовое меню ----------


def test_start_menu_has_expected_buttons() -> None:
    labels = _flat(kb.start_menu_keyboard())
    joined = " ".join(labels)
    for needle in ("Выбрать модель", "Настройки", "Что умею", "Команды", "Закрыть"):
        assert needle in joined, needle


def test_start_menu_callbacks_are_handled() -> None:
    """Каждый callback из стартового меню разобран в _on_menu."""
    src = _bot_source()
    for data in _callbacks(kb.start_menu_keyboard()):
        const = _const_name(data)
        assert const is not None, data
        assert f"kb.{const}" in src, f"нет ветки для {const} ({data})"


def _const_name(data: str) -> str | None:
    for name in dir(kb):
        if name.startswith("CB_") and getattr(kb, name) == data:
            return name
    return None


def test_start_handler_uses_start_menu() -> None:
    src = _bot_source()
    assert "texts.start_text(" in src
    assert "kb.start_menu_keyboard()" in src


def test_help_handler_uses_shared_text() -> None:
    src = _bot_source()
    assert "texts.HELP_TEXT" in src


def test_description_synced_at_startup() -> None:
    src = _bot_source()
    assert "set_my_description" in src
    assert "set_my_short_description" in src
    assert "_sync_bot_description(bot)" in src
