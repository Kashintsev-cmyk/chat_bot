"""Inline-клавиатуры и тексты меню настроек."""

from __future__ import annotations

from html import escape

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from chat_bot.models import (
    MODEL_IDS,
    MODELS,
    TIER_TITLES,
    TIERS,
    ModelInfo,
)
from chat_bot.settings import KEEP_RECENT_CHOICES, MAX_TOKENS_CHOICES, UserSettings
from chat_bot.state import SESSION_NAME_MAX_LEN

REASONING_LABELS: dict[str, str] = {
    "low": "🟢 low — быстро",
    "medium": "🟡 medium — баланс",
    "high": "🟠 high — глубоко",
    "xhigh": "🔴 xhigh — очень глубоко",
    "max": "🟣 max — максимум",
}

VERBOSITY_LABELS: dict[str, str] = {
    "low": "🟢 low — коротко",
    "medium": "🟡 medium — баланс",
    "high": "🟠 high — подробно",
    "xhigh": "🔴 xhigh — очень подробно",
    "max": "🟣 max — максимум",
}

# Короткие имена callback'ов: префиксы + индекс, чтобы уложиться в 64 байта.
CB_MENU = "st:menu"
CB_CLOSE = "st:close"
CB_NOOP = "st:noop"
CB_MODELS = "st:models"
CB_MODEL = "st:model:"  # + индекс модели
CB_MODEL_CARD = "st:card:"  # + индекс модели
CB_TIER = "st:tier:"  # + tier (fast|balanced|premium)
CB_REASONING = "st:reason"
CB_REASONING_SET = "st:reason:"  # + уровень
CB_VERBOSITY = "st:verbosity"
CB_VERBOSITY_SET = "st:verbosity:"  # + уровень
CB_TOKENS = "st:tokens"
CB_TOKENS_SET = "st:tokens:"  # + число
CB_COMPRESS = "st:compress"
CB_COMPRESS_TOGGLE = "st:compress:toggle"
CB_WEB = "st:web"
CB_WEB_TOGGLE = "st:web:toggle"
CB_REASON = "st:reasoning"
CB_REASON_TOGGLE = "st:reasoning:toggle"
CB_KEEP = "st:keep"
CB_EXPORT = "st:export"  # скачать активную сессию (.md)
CB_KEEP_SET = "st:keep:"  # + число
CB_SYSTEM = "st:system"
CB_SYSTEM_SET = "st:system:set"
CB_SYSTEM_CLEAR = "st:system:clear"
CB_RESET = "st:reset"
CB_RESET_CONFIRM = "st:reset:yes"
CB_HISTORY_CLEAR = "st:history:clear"
CB_ABOUT = "st:about"  # экран «Что умею» из стартового меню
CB_HELP = "st:help"  # справка по командам из стартового меню
CB_SESSIONS = "st:sessions"
CB_SESSION_SELECT = "st:session:"  # + безопасный короткий ID
CB_SESSION_RENAME = "st:rename:"  # + безопасный короткий ID
CB_SESSION_DELETE = "st:del:"  # + безопасный короткий ID (подтверждение)
# Не "st:delyes:" — такой префикс начинался бы с CB_SESSION_DELETE и ветки
# в _on_menu перепутались бы. "st:delok:" под префикс не попадает.
CB_SESSION_DELETE_OK = "st:delok:"  # + безопасный короткий ID (удалить)


def _btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _mark(active: bool, text: str) -> str:
    return f"✅ {text}" if active else text


def _caps_badges(model: ModelInfo | None) -> str:
    if model is None:
        return "—"
    caps = model.capabilities
    parts: list[str] = []
    if caps.reasoning:
        parts.append("🧠 reasoning")
    if caps.vision:
        parts.append("👁 vision")
    if caps.file_input:
        parts.append("📄 file")
    if caps.tools:
        parts.append("🔧 tools")
    if caps.web_search:
        parts.append("🌐 web")
    if caps.sampling_controls:
        parts.append("🎛 sampling")
    return " · ".join(parts) if parts else "—"


def settings_text(settings: UserSettings, model: ModelInfo | None, history: int) -> str:
    title = model.title if model else settings.model
    system = "задан" if settings.system else "нет"
    compress = "вкл" if settings.compression_on else "выкл"
    lines = [
        "⚙️ <b>Настройки</b>\n",
        f"🤖 Модель: <b>{title}</b>",
    ]
    # Гейт по reasoning_grading, а не по reasoning: градация усилий есть не у
    # всех reasoning-моделей (2026-11-21: у Claude 5.5 и GPT-6* — 0/N
    # endpoint'ов). Показывать уровень, который провайдер молча игнорирует,
    # значит обещать настройку, которой нет.
    if model is not None and model.capabilities.reasoning_grading:
        lines.append(f"💭 Reasoning: <b>{settings.reasoning_effort or '—'}</b>")
    if model is not None and model.capabilities.verbosity:
        lines.append(f"📏 Verbosity: <b>{settings.verbosity or '—'}</b>")
    lines.append(f"📏 Max tokens: <b>{settings.max_tokens}</b>")
    if model is not None and model.capabilities.web_search:
        web = "вкл" if settings.web_search else "выкл"
        lines.append(f"🌐 Web search: <b>{web}</b>")
    if model is not None and model.capabilities.reasoning_grading:
        shown = "вкл" if settings.show_reasoning else "выкл"
        lines.append(f"💭 Показ рассуждений: <b>{shown}</b>")
    lines.append(f"🧾 История: <b>{history}</b> сообщ.")
    lines.append(f"🗜 Сжатие: <b>{compress}</b> (последние {settings.keep_recent})")
    lines.append(f"📝 System prompt: <b>{system}</b>")
    return "\n".join(lines)


def _grid(
    buttons: list[InlineKeyboardButton], cols: int = 2
) -> list[list[InlineKeyboardButton]]:
    """Раскладка кнопок по столбцам: меньше строк, меню занимает меньше места."""
    return [buttons[i : i + cols] for i in range(0, len(buttons), cols)]


def main_menu_keyboard(model: ModelInfo | None) -> InlineKeyboardMarkup:
    # Reasoning и verbosity гейтятся НЕЗАВИСИМО: у Claude 5.5 и GPT-6* нет
    # градации reasoning_effort (0/N endpoint'ов), а verbosity есть — раньше
    # вторая кнопка пряталась вместе с первой.
    buttons: list[InlineKeyboardButton] = [_btn("🤖 Модель", CB_MODELS)]
    if model is not None and model.capabilities.reasoning_grading:
        buttons.append(_btn("💭 Reasoning", CB_REASONING))
    if model is not None and model.capabilities.verbosity:
        buttons.append(_btn("📏 Verbosity", CB_VERBOSITY))
    buttons.append(_btn("📏 Max tokens", CB_TOKENS))
    if model is not None and model.capabilities.web_search:
        buttons.append(_btn("🌐 Web search", CB_WEB))
    if model is not None and model.capabilities.reasoning_grading:
        buttons.append(_btn("💭 Рассуждения", CB_REASON))
    buttons += [
        _btn("🗜 Сжатие", CB_COMPRESS),
        _btn("📝 System prompt", CB_SYSTEM),
        _btn("🗂 Сессии", CB_SESSIONS),
        _btn("📥 Скачать сессию", CB_EXPORT),
        _btn("🧹 Очистить историю", CB_HISTORY_CLEAR),
        _btn("♻️ Сбросить настройки", CB_RESET),
    ]
    rows = _grid(buttons)
    rows.append([_btn("✖️ Закрыть", CB_CLOSE)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def start_menu_keyboard() -> InlineKeyboardMarkup:
    """Стартовое меню под /start: что есть в боте, без простыни текста.

    Порядок строк — по частоте: модель выбирают чаще всего, справку листают
    реже. Кнопка «Закрыть» убирает меню, чтобы не мешать диалогу.
    """
    rows: list[list[InlineKeyboardButton]] = [
        [_btn("🤖 Выбрать модель", CB_MODELS)],
        [_btn("🗂 Сессии", CB_SESSIONS)],
        [_btn("⚙️ Настройки", CB_MENU), _btn("✨ Что умею", CB_ABOUT)],
        [_btn("❓ Команды", CB_HELP)],
        [_btn("✖️ Закрыть", CB_CLOSE)],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def models_text(current: ModelInfo | None) -> str:
    title = current.title if current else "не выбрана"
    return f"🤖 <b>Выбор модели</b>\n\nТекущая: <b>{title}</b>"


def models_keyboard(current_id: str) -> InlineKeyboardMarkup:
    """Три кнопки-группы. Внутри — tier_models_keyboard(tier, ...)."""
    rows: list[list[InlineKeyboardButton]] = [
        [_btn(TIER_TITLES[tier], f"{CB_TIER}{tier}")] for tier in TIERS
    ]
    rows.append([_btn("⬅️ Назад", CB_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def tier_models_keyboard(tier: str, current_id: str) -> InlineKeyboardMarkup:
    """Модели одной группы + возврат к списку групп."""
    rows: list[list[InlineKeyboardButton]] = []
    for idx, mid in enumerate(MODEL_IDS):
        m = MODELS[mid]
        if m.tier != tier:
            continue
        rows.append([_btn(_mark(mid == current_id, m.title), f"{CB_MODEL_CARD}{idx}")])
    rows.append([_btn("⬅️ К группам", CB_MODELS)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def model_card_text(model: ModelInfo, is_current: bool) -> str:
    state = "выбрана" if is_current else "не выбрана"
    ctx = f"{model.capabilities.context_window:,}".replace(",", " ")
    return (
        f"🤖 <b>{model.title}</b>\n\n"
        f"{model.description}\n\n"
        f"{_caps_badges(model)}\n"
        f"📊 Контекст: {ctx} токенов\n"
        f"Статус: {state}"
    )


def model_card_keyboard(idx: int, is_current: bool, tier: str) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if not is_current:
        rows.append([_btn("✅ Выбрать эту модель", f"{CB_MODEL}{idx}")])
    rows.append([_btn(f"⬅️ К {TIER_TITLES.get(tier, 'группам')}", f"{CB_TIER}{tier}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reasoning_text(current: str, levels: tuple[str, ...]) -> str:
    return (
        "💭 <b>Уровень reasoning</b>\n\n"
        f"Текущий: <b>{current or '—'}</b>\n"
        f"Доступно: {', '.join(levels) if levels else '—'}"
    )


def reasoning_keyboard(current: str, levels: tuple[str, ...]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for level in levels:
        label = REASONING_LABELS.get(level, level)
        rows.append(
            [_btn(_mark(level == current, label), f"{CB_REASONING_SET}{level}")]
        )
    rows.append([_btn("⬅️ Назад", CB_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def verbosity_text(current: str, levels: tuple[str, ...]) -> str:
    return (
        "📏 <b>Verbosity (длина ответа)</b>\n\n"
        f"Текущий: <b>{current or '—'}</b>\n"
        f"Доступно: {', '.join(levels) if levels else '—'}"
    )


def verbosity_keyboard(current: str, levels: tuple[str, ...]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for level in levels:
        label = VERBOSITY_LABELS.get(level, level)
        rows.append(
            [_btn(_mark(level == current, label), f"{CB_VERBOSITY_SET}{level}")]
        )
    rows.append([_btn("⬅️ Назад", CB_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def tokens_text(current: int, limit: int) -> str:
    return (
        "📏 <b>Max tokens (лимит ответа)</b>\n\n"
        f"Текущий: <b>{current}</b>\n"
        f"Потолок модели: <b>{limit}</b>"
    )


def tokens_keyboard(current: int, limit: int) -> InlineKeyboardMarkup:
    valid = [v for v in MAX_TOKENS_CHOICES if v <= limit] or [MAX_TOKENS_CHOICES[0]]
    rows: list[list[InlineKeyboardButton]] = [
        [_btn(_mark(v == current, str(v)), f"{CB_TOKENS_SET}{v}")] for v in valid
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
    rows: list[list[InlineKeyboardButton]] = [[_btn(toggle, CB_COMPRESS_TOGGLE)]]
    rows.append(
        [
            _btn(_mark(v == settings.keep_recent, f"keep {v}"), f"{CB_KEEP_SET}{v}")
            for v in KEEP_RECENT_CHOICES
        ]
    )
    rows.append([_btn("⬅️ Назад", CB_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def web_search_text(settings: UserSettings, engine: str) -> str:
    state = "включён" if settings.web_search else "выключен"
    return (
        "🌐 <b>Поиск в интернете</b>\n\n"
        f"Статус: <b>{state}</b>\n"
        f"Движок: <b>{engine}</b>\n\n"
        "Модель сама ищет в интернете и присылает ссылки на источники. "
        "Учитывается в стоимости запроса: провайдер тарифицирует поиск "
        "как входные токены.\n\n"
        "Движок задаётся в <code>WEB_SEARCH_ENGINE</code>: <code>exa</code> "
        "дешевле, <code>native</code> тянет полные страницы в контекст "
        "(в замерах — до 16 раз дороже при том же ответе)."
    )


def web_search_keyboard(settings: UserSettings) -> InlineKeyboardMarkup:
    toggle = "⏸ Выключить" if settings.web_search else "▶️ Включить"
    rows: list[list[InlineKeyboardButton]] = [[_btn(toggle, CB_WEB_TOGGLE)]]
    rows.append([_btn("⬅️ Назад", CB_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reasoning_view_text(settings: UserSettings) -> str:
    """Экран «показывать рассуждения» — отдельно от уровня reasoning.

    Уровень (graдация усилий) и показ текста рассуждений — разные вещи:
    первый влияет на работу модели, второй только на то, что видит
    пользователь. Поэтому и кнопки разные.
    """
    state = "включён" if settings.show_reasoning else "выключен"
    return (
        "💭 <b>Показ рассуждений</b>\n\n"
        f"Статус: <b>{state}</b>\n\n"
        "Модель может возвращать цепочку рассуждений (chain-of-thought). "
        "Если включить, она появится под ответом свёрнутым блоком — "
        "его можно развернуть нажатием.\n\n"
        "Рассуждения бывают длиннее самого ответа, поэтому по умолчанию "
        "они скрыты. На стоимость это не влияет: токены рассуждений "
        "провайдер всё равно генерирует и тарифицирует."
    )


def reasoning_view_keyboard(settings: UserSettings) -> InlineKeyboardMarkup:
    toggle = "⏸ Скрыть" if settings.show_reasoning else "▶️ Показывать"
    rows: list[list[InlineKeyboardButton]] = [[_btn(toggle, CB_REASON_TOGGLE)]]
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


def sessions_keyboard(sessions: list[tuple[str, str, bool]]) -> InlineKeyboardMarkup:
    """Список сессий: выбор + ✏️ переименование + 🗑 удаление в той же строке.

    Имя не уходит в callback_data (лимит Telegram — 64 байта), там только
    короткий id, поэтому имя может быть любой длины и с любыми символами.
    """
    rows: list[list[InlineKeyboardButton]] = []
    for session_id, name, active in sessions:
        rows.append(
            [
                _btn(
                    ("✅ " if active else "") + name[:40],
                    f"{CB_SESSION_SELECT}{session_id}",
                ),
                _btn("✏️", f"{CB_SESSION_RENAME}{session_id}"),
                _btn("🗑", f"{CB_SESSION_DELETE}{session_id}"),
            ]
        )
    rows.append([_btn("➕ Новая сессия", CB_SESSIONS + ":new")])
    rows.append([_btn("✖️ Закрыть", CB_CLOSE)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def session_delete_text(name: str, history: int) -> str:
    """Подтверждение удаления: показываем и имя, и объём теряемой истории."""
    return (
        "🗑 <b>Удалить сессию?</b>\n\n"
        f"<b>{escape(name)}</b> и вся её история ({history} сообщ.) "
        "будут удалены безвозвратно.\n\n"
        "Настройки модели при этом не меняются."
    )


def session_delete_keyboard(session_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_btn("🗑 Удалить", f"{CB_SESSION_DELETE_OK}{session_id}")],
            [_btn("⬅️ Отмена", CB_SESSIONS)],
        ]
    )


def session_rename_text(name: str) -> str:
    return (
        "✏️ <b>Переименование сессии</b>\n\n"
        f"Текущее имя: <b>{escape(name)}</b>\n"
        f"Отправьте новое название одним сообщением (до {SESSION_NAME_MAX_LEN} "
        "символов). /cancel — отменить."
    )


def session_rename_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_btn("⬅️ Отмена", CB_SESSIONS)]])


def vision_unsupported_text(model: ModelInfo | None) -> str:
    title = model.title if model else "Текущая модель"
    return (
        f"👁 <b>{title}</b> не принимает изображения.\n\n"
        "Переключитесь на модель с vision и пришлите фото снова."
    )


def vision_switch_keyboard(current: ModelInfo | None) -> InlineKeyboardMarkup:
    """Кнопки переключения на vision-модель: сначала модели той же группы."""
    items = [
        (idx, MODELS[mid])
        for idx, mid in enumerate(MODEL_IDS)
        if MODELS[mid].capabilities.vision and mid != (current.id if current else None)
    ]
    if current is not None:
        # sort стабильный: внутри группы порядок каталога сохраняется.
        items.sort(key=lambda pair: pair[1].tier != current.tier)
    return InlineKeyboardMarkup(
        inline_keyboard=[[_btn(m.title, f"{CB_MODEL}{idx}")] for idx, m in items]
    )
