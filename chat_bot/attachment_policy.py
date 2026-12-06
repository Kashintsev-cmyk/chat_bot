"""SSOT для вложений: типы файлов и лимиты для Telegram-бота и веб-клиента.

Лимиты запросов к RouterAI: изображения до 20 МБ, документы и текст до 25 МБ,
все вложения одного запроса вместе до 32 МБ и не более 20 файлов.

Модуль не зависит от aiogram, FastAPI и других чатовых модулей: его можно
импортировать откуда угодно без циклов.
"""

from __future__ import annotations

from typing import Any

MAX_IMAGE_BYTES = 20_000_000
MAX_DOCUMENT_BYTES = 25_000_000
MAX_TOTAL_ATTACHMENT_BYTES = 32_000_000
MAX_FILES_PER_REQUEST = 20
# Текст вставляется в промпт целиком, поэтому лимит по символам, а не только
# по байтам: 400K символов ≈ 130K токенов по эвристике len/3 (estimate_tokens).
# Больший файл отказом, а не молчаливым раздуванием стоимости запроса.
MAX_INLINE_TEXT_CHARS = 400_000

IMAGE_MIMES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif"}
)
IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})

PDF_EXTENSIONS: frozenset[str] = frozenset({".pdf"})

# Office-форматы: RouterAI принимает их через Files API (file_id), а не inline.
OFFICE_EXTENSIONS: frozenset[str] = frozenset({".docx", ".xlsx", ".pptx"})

# Текст в UTF-8: вставляется в промпт целиком.
TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".txt",
        ".md",
        ".markdown",
        ".json",
        ".ndjson",
        ".jsonl",
        ".csv",
        ".tsv",
        ".xml",
        ".html",
        ".htm",
        ".svg",
        ".yaml",
        ".yml",
        ".py",
        ".sql",
        ".sh",
    }
)

DOCUMENT_EXTENSIONS: frozenset[str] = frozenset(
    {*PDF_EXTENSIONS, *OFFICE_EXTENSIONS, *TEXT_EXTENSIONS}
)

# Web-клиент принимает то же, что бот: изображения + документы.
WEB_ACCEPT_EXTENSIONS: frozenset[str] = frozenset(
    {*IMAGE_EXTENSIONS, *DOCUMENT_EXTENSIONS}
)


def megabytes(size: int) -> str:
    """Текст размера для пользователя, округление вниз до 0.1 МБ.

    25_000_000 -> '25 МБ'; 14_999_952 -> '14.9 МБ' (не '15': иначе файл
    14.95 МБ получил бы отказ «больше 15 МБ»).
    """
    return f"{size // 100_000 / 10:g} МБ"


def accept_attribute() -> str:
    """Значение атрибута accept для <input type=file>."""
    image_types = sorted(IMAGE_MIMES)
    extensions = sorted(WEB_ACCEPT_EXTENSIONS - IMAGE_EXTENSIONS)
    return ",".join([*image_types, *extensions])


def public_config() -> dict[str, Any]:
    """Лимиты и типы для веб-клиента (отдаётся через /api/config)."""
    return {
        "limits": {
            "image_bytes": MAX_IMAGE_BYTES,
            "document_bytes": MAX_DOCUMENT_BYTES,
            "total_bytes": MAX_TOTAL_ATTACHMENT_BYTES,
            "files": MAX_FILES_PER_REQUEST,
            "inline_text_chars": MAX_INLINE_TEXT_CHARS,
        },
        "accept": accept_attribute(),
        "office_extensions": sorted(OFFICE_EXTENSIONS),
    }
