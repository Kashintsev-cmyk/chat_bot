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

from chat_bot.models import MODELS, TIER_TITLES, TIERS

SHORT_DESCRIPTION_LIMIT = 120
DESCRIPTION_LIMIT = 512

# Показывается в карточке бота в списке чатов и над полем ввода.
SHORT_DESCRIPTION = (
    "Восемь LLM: Claude 5.5, GPT-6 и DeepSeek. Фото, PDF и Office, "
    "reasoning и verbosity. Сессии по темам."
)

# Показывается на пустом экране «Начать» до первого /start.
DESCRIPTION = (
    "Чат с восемью LLM через RouterAI: Claude Haiku / Sonnet / Opus 5.5, "
    "GPT-6 Luna Pro, GPT-6.1 Terra / Sol Pro, DeepSeek V4.1 Flash и V4 Pro.\n"
    "\n"
    "— текст — ответ модели с учётом истории диалога;\n"
    "— отдельные сессии по темам: создавайте новые и возвращайтесь к старым;\n"
    "— фото и скриншоты — модели с vision;\n"
    "— документы: PDF, DOCX, XLSX, PPTX, Markdown, JSON, CSV, код;\n"
    "— reasoning effort, verbosity, лимит токенов, system prompt;\n"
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


def start_text(model_title: str, history: int) -> str:
    """Приветствие /start под текущую сессию."""
    return (
        "👋 <b>Привет!</b> Я чат с восемью LLM — Claude, GPT-6 и DeepSeek.\n\n"
        f"Сейчас выбрана: <b>{model_title}</b>\n"
        f"История диалога: <b>{history}</b> сообщ.\n\n"
        "Просто напишите вопрос — отвечу с учётом истории. "
        "Можно прислать фото или документ.\n\n"
        "/settings — модель, reasoning, system prompt\n"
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
        "(Markdown, TXT, JSON, CSV, XML, HTML, YAML, код). До 10 МБ.",
        "",
        "⚙️ <b>Настройки на каждого пользователя</b> — модель, reasoning "
        "effort, verbosity, лимит токенов, сжатие истории, свой system prompt.",
        "",
        "💰 <b>Стоимость</b> — под каждым ответом строка с токенами и ценой.",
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
    "/settings — настройки: модель, reasoning, verbosity, лимит токенов,\n"
    "сжатие истории, system prompt\n"
    "/model — выбор модели по группам\n"
    "/reasoning — уровень рассуждений\n"
    "/verbosity — длина ответа\n"
    "/new [название] — начать отдельную сессию, сохранив текущую\n"
    "/sessions — выбрать или продолжить старую сессию\n"
    "/reset — сбросить настройки и историю\n"
    "/help — эта справка\n\n"
    "Любой текст — запрос к текущей модели. Фото — на модели с vision.\n"
    "Документы — PDF, DOCX, XLSX, PPTX и текстовые файлы."
)
