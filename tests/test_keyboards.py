from chat_bot.keyboards import (
    CB_CLOSE,
    CB_EXPORT,
    main_menu_keyboard,
    model_card_text,
    models_keyboard,
    settings_text,
)
from chat_bot.models import get_model
from chat_bot.settings import UserSettings


def _flat_rows(kb):
    return [[btn.text for btn in row] for row in kb.inline_keyboard]


def test_main_menu_has_reasoning_for_graded_models():
    """Кнопка Reasoning — только там, где уровень реально применяется.

    Проба 2026-12-18: применяется у DeepSeek, GPT-6*, Claude; у Gemini нет.
    """
    for model_id in (
        "deepseek/deepseek-v4.1-flash-1017",
        "openai/gpt-6-luna",
        "anthropic/claude-haiku-5.5",
        "anthropic/claude-sonnet-5.5",
    ):
        m = get_model(model_id)
        assert m is not None
        rows = _flat_rows(main_menu_keyboard(m))
        assert any("Reasoning" in t for row in rows for t in row), model_id


def test_main_menu_no_reasoning_but_verbosity_for_gemini():
    """У Gemini рассуждение есть, а градация не применяется — кнопки независимы."""
    m = get_model("google/gemini-4-hydrogen")
    assert m is not None
    assert m.capabilities.reasoning is True
    assert m.capabilities.reasoning_grading is False
    rows = _flat_rows(main_menu_keyboard(m))
    assert not any("Reasoning" in t for row in rows for t in row)
    assert any("Verbosity" in t for row in rows for t in row)


def test_main_menu_does_not_show_max_tokens():
    for mid in (
        "anthropic/claude-haiku-5.5",
        "deepseek/deepseek-v4.1-flash-1017",
    ):
        m = get_model(mid)
        assert m is not None
        rows = _flat_rows(main_menu_keyboard(m))
        assert not any("Max tokens" in t for row in rows for t in row), mid


def test_main_menu_none_still_renders():
    rows = _flat_rows(main_menu_keyboard(None))
    assert len(rows) > 0


def test_main_menu_has_export_button():
    kb = main_menu_keyboard(None)
    callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]
    assert CB_EXPORT in callbacks


def test_main_menu_uses_two_columns():
    """Меню в два столбца, внизу — отдельная кнопка закрытия."""
    kb = main_menu_keyboard(get_model("anthropic/claude-haiku-5.5"))
    widths = [len(row) for row in kb.inline_keyboard]
    assert max(widths) == 2
    assert len(kb.inline_keyboard[-1]) == 1
    assert kb.inline_keyboard[-1][0].callback_data == CB_CLOSE


def test_main_menu_hides_compression_button():
    kb = main_menu_keyboard(get_model("anthropic/claude-haiku-5.5"))
    buttons = [btn for row in kb.inline_keyboard for btn in row]
    assert all("Сжатие" not in btn.text for btn in buttons)
    assert all(btn.callback_data != "st:compress" for btn in buttons)


def test_models_keyboard_has_tier_headers():
    rows = _flat_rows(models_keyboard("anthropic/claude-haiku-5.5"))
    headers = [t for row in rows for t in row if t.startswith(("🚀", "⚖️", "💎"))]
    assert len(headers) == 3


def test_model_card_shows_badges():
    m = get_model("deepseek/deepseek-v4.1-flash-1017")
    assert m is not None
    text = model_card_text(m, is_current=False)
    assert "🔧 tools" in text
    assert "🌐 web" not in text


def test_settings_text_hides_reasoning_when_unsupported():
    m = get_model("deepseek/deepseek-v4.1-flash-1017")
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


# ---------- M2b: verbosity UI ----------


def test_main_menu_has_verbosity_for_claude():
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    rows = _flat_rows(main_menu_keyboard(m))
    assert any("Verbosity" in t for row in rows for t in row)


def test_main_menu_no_verbosity_when_unsupported():
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    m_no = type(m)(
        id=m.id,
        title=m.title,
        description=m.description,
        tier=m.tier,
        capabilities=type(m.capabilities)(verbosity_levels=()),
    )
    rows = _flat_rows(main_menu_keyboard(m_no))
    assert not any("Verbosity" in t for row in rows for t in row)


def test_verbosity_keyboard_has_all_levels():
    from chat_bot.keyboards import verbosity_keyboard

    levels = ("low", "medium", "high", "xhigh", "max")
    kb = verbosity_keyboard("medium", levels)
    # 5 уровней + ⬅️ Назад = 6 строк
    assert len(kb.inline_keyboard) == 6


def test_verbosity_keyboard_marks_current():
    from chat_bot.keyboards import verbosity_keyboard

    levels = ("low", "medium", "high")
    kb = verbosity_keyboard("medium", levels)
    marked = [row[0].text for row in kb.inline_keyboard[:-1] if "✅" in row[0].text]
    assert len(marked) == 1
    assert "medium" in marked[0]


def test_settings_text_shows_verbosity():
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    s = UserSettings(model=m.id, reasoning_effort="medium", verbosity="high")
    text = settings_text(s, m, history=0)
    assert "Verbosity" in text
    assert "high" in text


def test_settings_text_hides_verbosity_when_unsupported():
    m = get_model("anthropic/claude-haiku-5.5")
    assert m is not None
    m_no = type(m)(
        id=m.id,
        title=m.title,
        description=m.description,
        tier=m.tier,
        capabilities=type(m.capabilities)(verbosity_levels=()),
    )
    s = UserSettings(model=m.id, verbosity="")
    text = settings_text(s, m_no, history=0)
    assert "Verbosity" not in text


# ---------- клавиатура сессий ----------


def test_sessions_keyboard_has_rename_button():
    """У каждой сессии — выбор, ✏️ переименование и 🗑 удаление в той же строке."""
    from chat_bot.keyboards import sessions_keyboard

    kb = sessions_keyboard([("abc", "Первая", True), ("def", "Вторая", False)])
    rows = kb.inline_keyboard
    assert [btn.callback_data for btn in rows[0]] == [
        "st:session:abc",
        "st:rename:abc",
        "st:del:abc",
    ]
    assert [btn.callback_data for btn in rows[1]] == [
        "st:session:def",
        "st:rename:def",
        "st:del:def",
    ]
    assert rows[0][0].text.startswith("✅")


def test_sessions_keyboard_has_new_and_close():
    from chat_bot.keyboards import sessions_keyboard

    kb = sessions_keyboard([("abc", "Тема", False)])
    callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]
    assert "st:sessions:new" in callbacks
    assert "st:close" in callbacks


def test_sessions_keyboard_long_name_fits_button():
    """Имя обрезается до 40 символов, чтобы кнопка не разъехалась."""
    from chat_bot.keyboards import sessions_keyboard

    kb = sessions_keyboard([("abc", "я" * 100, False)])
    assert len(kb.inline_keyboard[0][0].text) == 40


def test_session_rename_text_escapes_name():
    from chat_bot.keyboards import session_rename_text

    text = session_rename_text("<b>злое</b>")
    assert "&lt;b&gt;" in text
    assert "/cancel" in text


def test_session_delete_keyboard_has_confirm_and_cancel():
    from chat_bot.keyboards import session_delete_keyboard

    kb = session_delete_keyboard("abc")
    callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]
    assert callbacks == ["st:delok:abc", "st:sessions"]


def test_session_delete_prefixes_do_not_shadow_each_other():
    """st:del: не должен быть префиксом st:delok: — иначе ветки _on_menu путаются.

    В _on_menu проверки идут по startswith, и более общий префикс съел бы
    подтверждение удаления, если бы оно начиналось с того же текста.
    """
    from chat_bot.keyboards import CB_SESSION_DELETE, CB_SESSION_DELETE_OK

    assert not CB_SESSION_DELETE_OK.startswith(CB_SESSION_DELETE)


def test_session_delete_text_shows_name_and_history_and_escapes():
    from chat_bot.keyboards import session_delete_text

    text = session_delete_text("<b>Работа</b>", 42)
    assert "&lt;b&gt;" in text
    assert "42" in text
    assert "безвозвратно" in text
