"""Перевод ответа модели (Markdown-подобный) в Telegram HTML.

Модели отвечают с **жирным**, `кодом` и ```блоками```. Telegram без parse_mode
показывает их как есть, а с parse_mode=HTML нужно экранировать < > & — поэтому
сначала экранируем весь текст, затем конвертируем разметку.
"""

from __future__ import annotations

import html
import re

_CODE_BLOCK = re.compile(r"```[^\n]*\n?(.*?)```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*([^*\n]+?)\*\*")


def to_telegram_html(text: str) -> str:
    """Конвертировать ответ модели в HTML для Telegram."""
    # Блоки кода вынимаем в заглушки, чтобы внутри них не действовала остальная
    # разметка; сами блоки экранируем отдельно.
    blocks: list[str] = []

    def stash_block(match: re.Match[str]) -> str:
        blocks.append(f"<pre>{html.escape(match.group(1).rstrip())}</pre>")
        return f"\x00{len(blocks) - 1}\x00"

    work = _CODE_BLOCK.sub(stash_block, text)
    work = html.escape(work, quote=False)
    work = _INLINE_CODE.sub(lambda m: f"<code>{m.group(1)}</code>", work)
    work = _BOLD.sub(lambda m: f"<b>{m.group(1)}</b>", work)

    for idx, block in enumerate(blocks):
        work = work.replace(f"\x00{idx}\x00", block)
    return work
