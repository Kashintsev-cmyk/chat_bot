"""Экспорт истории чата в Markdown: отдельный файл на каждую сессию.

Образец — `/history` с выгрузкой `.md` из agent-coder. Здесь проще: у chat_bot
одна роль на сообщение (user/assistant), инструментов нет, поэтому секции
строятся только из `Message.role` и `Message.content`.

Имя файла содержит имя сессии, чтобы по списке файлов было видно, о чём
каждая сессия. Файл собирается в памяти и отправляется через
`BufferedInputFile`: systemd-unit запускается с `ProtectSystem=strict`,
писать на диск для экспорта не нужно.
"""

from __future__ import annotations

import re
from datetime import datetime

from chat_bot.state import NamedSession

ROLE_TITLES = {"user": "👤 Пользователь", "assistant": "🤖 Ассистент"}
EMPTY_TEXT = "_(пусто)_"
# Имя сессии попадает в имя файла: всё, что не буква/цифра/дефис, — в «_».
_UNSAFE = re.compile(r"[^\w-]+")


def session_filename(item: NamedSession, exported_at: datetime) -> str:
    """Имя файла вида `<имя сессии>_<id>_<YYYYmmdd_HHMMSS>.md`.

    `id` добавлен, чтобы две сессии с одинаковым именем не затирали друг друга
    в списке файлов. Имя очищено от пробелов и символов, опасных для путей.
    """
    slug = _UNSAFE.sub("_", item.name).strip("_") or "session"
    stamp = exported_at.strftime("%Y%m%d_%H%M%S")
    return f"{slug}_{item.id}_{stamp}.md"


def render_session_markdown(
    item: NamedSession,
    *,
    active: bool,
    exported_at: datetime,
) -> str:
    """Собрать Markdown одной сессии.

    Сводка компрессии (если есть) выводится отдельным блоком — иначе
    непонятно, откуда в модели «памяти» о давно удалённых сообщениях.
    """
    marker = " (активная)" if active else ""
    lines: list[str] = [
        f"# Сессия: {item.name}{marker}",
        "",
        f"_Экспортировано: {exported_at.strftime('%Y-%m-%d %H:%M:%S')}_",
        "",
    ]
    summary = item.session.compression.summary.strip()
    if summary:
        lines.append("> **Сводка сжатия:**")
        lines.extend(f"> {line}" if line else ">" for line in summary.splitlines())
        lines.append("")
    if not item.session.history:
        lines.append("_Сообщений нет._")
        lines.append("")
    for message in item.session.history:
        title = ROLE_TITLES.get(message.role, message.role)
        content = message.content.strip() or EMPTY_TEXT
        lines.append(f"### {title}")
        lines.append("")
        lines.append(content)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
