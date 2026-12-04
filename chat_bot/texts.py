"""Тексты, которые видит пользователь до первого запроса к модели.

Единственный источник правды для описания бота, `/start`, `/help` и экрана
«Что умею». Описание и короткое описание бот выставляет сам при старте
(`set_my_description` / `set_my_short_description`), поэтому лимиты Bot API
проверяются тестами: при превышении Telegram отвечает 400 и описание молча
не обновляется.

Лимиты Bot API:
    short_description — 120 символов;
    description       — 512 символов.

Списки моделей здесь не дублируются — они собираются из capability-реестра
(`chat_bot.models`), чтобы описание не расходилось с реальностью после
обновления каталога RouterAI.
"""

from __future__ import annotations

from html import escape

from chat_bot.models import MODELS, TIER_TITLES, TIERS

SHORT_DESCRIPTION_LIMIT = 120
DESCRIPTION_LIMIT = 512

# Показывается в карточке бота в списке чатов и над полем ввода.
SHORT_DESCRIPTION = (
    "Восемь LLM: Claude 5.5, GPT-6 и DeepSeek. Фото, документы, "
    "настройки модели и отдельные сессии по темам."
)

# Показывается на пустом экране «Начать» до первого /start.
DESCRIPTION = (
    "Чат с восемью LLM через RouterAI: Claude Haiku / Sonnet / Opus 5.5, "
    "GPT-6 Luna, GPT-6.1 Terra / Sol, DeepSeek V4.1 Flash и V4 Pro.\n"
    "\n"
    "— текст — ответ модели с учётом истории диалога;\n"
    "— сессии по темам с переименованием и удалением;\n"
    "— фото и скриншоты — модели с vision;\n"
    "— документы: PDF, DOCX, XLSX, PPTX, Markdown, JSON, CSV и код;\n"
    "— настройки: reasoning effort, verbosity, лимит токенов и system prompt;\n"
    "— сжатие истории и стоимость ответа.\n"
    "\n"
    "/settings — модель и параметры, /help — все команды."
)


def _tier_line() -> list[str]:
    """Строки «группа: модели» из реестра — не хардкод."""
    lines: list[str] = []
    for tier in TIERS:
        titles = [m.title for m in MODELS.values() if m.tier == tier]
        if titles:
            lines.append(f"{TIER_TITLES[tier]}: {', '.join(titles)}")
    return lines


def start_text(
    model_title: str,
    history: int,
    user_name: str | None = None,
) -> str:
    """Приветствие /start под текущую сессию."""
    name = escape(user_name.strip()) if user_name and user_name.strip() else None
    greeting = f"👋 <b>Привет, {name}!</b>" if name else "👋 <b>Привет!</b>"

    return (
        f"{greeting} Я чат с восемью LLM — Claude, GPT-6 и DeepSeek.\n\n"
        f"Сейчас выбрана: <b>{escape(model_title)}</b>\n"
        f"История диалога: <b>{history}</b> сообщ.\n\n"
        "Напишите вопрос — отвечу с учётом истории. "
        "Можно прислать фото или документ.\n\n"
        "/settings — модель и параметры\n"
        "/help — все команды"
    )


def about_text() -> str:
    """Экран «Что умею» из кнопки стартового меню."""
    lines = [
        "✨ <b>Что умею</b>\n",
        "💬 <b>Диалог</b> — любой текст уходит в выбранную модель вместе "
        "с историей. Длинная история сжимается в сводку, чтобы не упереться "
        "в контекст.",
        "",
        "👁 <b>Фото и скриншоты</b> — модели с vision. На модели без vision "
        "бот предложит переключиться.",
        "",
        "📄 <b>Документы</b> — PDF, DOCX, XLSX, PPTX и текстовые форматы "
        "(Markdown, TXT, JSON, CSV, XML, HTML, YAML, код). До 25 МБ на документ, "
        "до 32 МБ на все вложения сообщения.",
        "",
        "⚙️ <b>Настройки на каждого пользователя</b> — модель, reasoning "
        "effort, verbosity, лимит токенов, сжатие истории, свой system prompt.",
        "",
        "💰 <b>Стоимость</b> — под каждым ответом строка с токенами и ценой.",
        "",
        "🗂 <b>Сессии по темам</b> — создавайте новые и возвращайтесь к старым, "
        "не смешивая контексты. Каждую можно переименовать командой /rename "
        "или кнопкой ✏️ в списке.",
        "",
        "🤖 <b>Модели</b>",
        *_tier_line(),
        "",
        "Команды — /help",
    ]
    return "\n".join(lines)


HELP_TEXT = (
    "🤖 <b>chat_bot — команды</b>\n\n"
    "/start — приветствие и стартовое меню\n"
    "/settings — модель и параметры: reasoning, verbosity, лимит токенов,\n"
    "сжатие истории, system prompt\n"
    "/model — выбор модели по группам\n"
    "/reasoning — уровень рассуждений\n"
    "/verbosity — длина ответа\n"
    "/web — поиск в интернете (вкл/выкл, только для моделей с 🌐)\n"
    "/new [название] — начать отдельную сессию, сохранив текущую\n"
    "/sessions — выбрать или продолжить старую сессию\n"
    "/export — выгрузить историю всех сессий в Markdown\n"
    "/rename [название] — переименовать текущую сессию\n"
    "/delete — удалить текущую сессию (с подтверждением)\n"
    "/cancel — отменить ожидаемый ввод (system prompt, имя сессии)\n"
    "/reset — сбросить настройки и историю\n"
    "/help — эта справка\n\n"
    "Любой текст — запрос к текущей модели. Фото — на модели с vision.\n"
    "Документы — PDF, DOCX, XLSX, PPTX и текстовые файлы."
)
