"""Inline-клавиатуры и тексты меню настроек."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from chat_bot.models import MODELS, ModelInfo
from chat_bot.settings import KEEP_RECENT_CHOICES, MAX_TOKENS_CHOICES, UserSettings

REASONING_LABELS: dict[str, str] = {
    "none": "⚪ none — без раздумий",
    "low": "🟢 low — быстро",
    "medium": "🟡 medium — баланс",
    "high": "🟠 high — глубоко",
    "max": "🔴 max — максимум",
}

# Короткие имена callback'ов: префиксы + индекс, чтобы уложиться в 64 байта.
CB_MENU = "st:menu"
CB_CLOSE = "st:close"
CB_MODELS = "st:models"
CB_MODEL = "st:model:"  # + индекс модели
CB_MODEL_CARD = "st:card:"  # + индекс модели
CB_REASONING = "st:reason"
CB_REASONING_SET = "st:reason:"  # + уровень
CB_TOKENS = "st:tokens"
CB_TOKENS_SET = "st:tokens:"  # + число
CB_COMPRESS = "st:compress"
CB_COMPRESS_TOGGLE = "st:compress:toggle"
CB_KEEP = "st:keep"
CB_KEEP_SET = "st:keep:"  # + число
CB_SYSTEM = "st:system"
CB_SYSTEM_SET = "st:system:set"
CB_SYSTEM_CLEAR = "st:system:clear"
CB_RESET = "st:reset"
CB_RESET_CONFIRM = "st:reset:yes"
CB_HISTORY_CLEAR = "st:history:clear"


def _btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _mark(active: bool, text: str) -> str:
    return f"✅ {text}" if active else text


def settings_text(settings: UserSettings, model: ModelInfo | None, history: int) -> str:
    title = model.title if model else settings.model
    system = "задан" if settings.system else "нет"
    compress = "вкл" if settings.compression_on else "выкл"
    return (
        "⚙️ <b>Настройки</b>\n\n"
        f"🤖 Модель: <b>{title}</b>\n"
        f"💭 Reasoning: <b>{settings.reasoning_effort}</b>\n"
        f"📏 Max tokens: <b>{settings.max_tokens}</b>\n"
        f"🧾 История: <b>{history}</b> сообщ.\n"
        f"🗜 Сжатие: <b>{compress}</b> (последние {settings.keep_recent})\n"
        f"📝 System prompt: <b>{system}</b>"
    )


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_btn("🤖 Модель", CB_MODELS)],
            [_btn("💭 Reasoning", CB_REASONING), _btn("📏 Max tokens", CB_TOKENS)],
            [_btn("🗜 Сжатие", CB_COMPRESS), _btn("📝 System prompt", CB_SYSTEM)],
            [_btn("🧹 Очистить историю", CB_HISTORY_CLEAR)],
            [_btn("♻️ Сбросить настройки", CB_RESET)],
            [_btn("✖️ Закрыть", CB_CLOSE)],
        ]
    )


def models_text(current: ModelInfo | None) -> str:
    title = current.title if current else "не выбрана"
    return f"🤖 <b>Выбор модели</b>\n\nТекущая: <b>{title}</b>"


def models_keyboard(current_id: str) -> InlineKeyboardMarkup:
    rows = []
    for idx, model in enumerate(MODELS):
        rows.append(
            [
                _btn(
                    _mark(model.id == current_id, model.title),
                    f"{CB_MODEL_CARD}{idx}",
                )
            ]
        )
    rows.append([_btn("⬅️ Назад", CB_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def model_card_text(model: ModelInfo, is_current: bool) -> str:
    state = "выбрана" if is_current else "не выбрана"
    return f"🤖 <b>{model.title}</b>\n\n{model.description}\n\nСтатус: {state}"


def model_card_keyboard(idx: int, is_current: bool) -> InlineKeyboardMarkup:
    rows = []
    if not is_current:
        rows.append([_btn("✅ Выбрать эту модель", f"{CB_MODEL}{idx}")])
    rows.append([_btn("⬅️ К списку", CB_MODELS)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reasoning_text(current: str, levels: tuple[str, ...]) -> str:
    return (
        "💭 <b>Уровень reasoning</b>\n\n"
        f"Текущий: <b>{current}</b>\n"
        f"Доступно: {', '.join(levels)}"
    )


def reasoning_keyboard(current: str, levels: tuple[str, ...]) -> InlineKeyboardMarkup:
    rows = []
    for level in levels:
        label = REASONING_LABELS.get(level, level)
        rows.append(
            [_btn(_mark(level == current, label), f"{CB_REASONING_SET}{level}")]
        )
    rows.append([_btn("⬅️ Назад", CB_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def tokens_text(current: int) -> str:
    return f"📏 <b>Max tokens (лимит ответа)</b>\n\nТекущий: <b>{current}</b>"


def tokens_keyboard(current: int) -> InlineKeyboardMarkup:
    rows = [
        [_btn(_mark(v == current, str(v)), f"{CB_TOKENS_SET}{v}")]
        for v in MAX_TOKENS_CHOICES
    ]
    rows.append([_btn("⬅️ Назад", CB_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def compression_text(settings: UserSettings, summary_ready: bool) -> str:
    state = "включено" if settings.compression_on else "выключено"
    summary = "есть" if summary_ready else "пока нет"
    return (
        "🗜 <b>Сжатие истории</b>\n\n"
        f"Статус: <b>{state}</b>\n"
        f"Последние сообщения без сжатия: <b>{settings.keep_recent}</b>\n"
        f"Сводка старой части: <b>{summary}</b>\n\n"
        "Когда диалог становится длинным, старая часть заменяется краткой сводкой."
    )


def compression_keyboard(settings: UserSettings) -> InlineKeyboardMarkup:
    toggle = "⏸ Выключить" if settings.compression_on else "▶️ Включить"
    rows = [[_btn(toggle, CB_COMPRESS_TOGGLE)]]
    rows.append(
        [
            _btn(_mark(v == settings.keep_recent, f"keep {v}"), f"{CB_KEEP_SET}{v}")
            for v in KEEP_RECENT_CHOICES
        ]
    )
    rows.append([_btn("⬅️ Назад", CB_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def system_text(settings: UserSettings) -> str:
    current = settings.system or "не задан"
    return (
        "📝 <b>System prompt</b>\n\n"
        f"Текущий: <i>{current}</i>\n\n"
        "Нажмите «Изменить» и отправьте новый текст следующим сообщением."
    )


def system_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_btn("✏️ Изменить", CB_SYSTEM_SET)],
            [_btn("🗑 Убрать", CB_SYSTEM_CLEAR)],
            [_btn("⬅️ Назад", CB_MENU)],
        ]
    )


def reset_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_btn("✅ Да, сбросить", CB_RESET_CONFIRM)],
            [_btn("⬅️ Отмена", CB_MENU)],
        ]
    )
