"""Подготовка изображений из Telegram для vision-моделей.

Модуль намеренно не зависит от aiogram: принимает любые объекты с полями
width/height/file_size (PhotoSize) и сырые байты. Так его можно тестировать
без сети и без Telegram.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from typing import Any

# Потолок на размер картинки: base64 раздувает данные на треть, а история
# хранится в памяти процесса.
MAX_IMAGE_BYTES = 20_000_000

# Telegram отдаёт снимок в нескольких разрешениях. Берём максимальный,
# который не шире MAX_PHOTO_WIDTH: vision-моделям больше не нужно,
# а платим мы за пиксели.
MAX_PHOTO_WIDTH = 1600
MIN_PHOTO_WIDTH = 512

_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)

SUPPORTED_MIMES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif"}
)

NOT_IMAGE_TEXT = "Поддерживаются только изображения: PNG, JPEG, WebP, GIF."


def sniff_mime(data: bytes) -> str | None:
    """Определить тип картинки по сигнатуре файла.

    `mime_type` от клиента не используем: он приходит от пользователя и
    может не соответствовать содержимому.
    """
    for magic, mime in _MAGIC:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def pick_photo_size(sizes: Sequence[Any]) -> Any | None:
    """Выбрать подходящий размер снимка среди вариантов Telegram.

    Предпочитаем не шире MAX_PHOTO_WIDTH; если таких нет — самый маленький,
    чтобы не тащить в память заведомо лишние мегабайты.
    """
    if not sizes:
        return None
    fitting = [s for s in sizes if int(getattr(s, "width", 0) or 0) <= MAX_PHOTO_WIDTH]
    pool = fitting or [min(sizes, key=lambda s: int(getattr(s, "width", 0) or 0))]
    return max(
        pool,
        key=lambda s: (
            int(getattr(s, "width", 0) or 0) * int(getattr(s, "height", 0) or 0)
        ),
    )


def to_data_url(data: bytes, mime: str) -> str:
    """Упаковать байты в data-URL — RouterAI принимает их в image_url."""
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def size_error(size: int | None) -> str | None:
    """Текст отказа, если файл заведомо больше лимита; иначе None."""
    if size is not None and size > MAX_IMAGE_BYTES:
        limit = f"{MAX_IMAGE_BYTES // 1_000_000} МБ"
        return f"Изображение больше {limit}. Уменьшите его и отправьте снова."
    return None


def attachment_error(sizes: Sequence[Any], document: Any | None) -> str | None:
    """Проверить вложение ДО скачивания. Возвращает текст отказа или None.

    `sizes` — message.photo (список PhotoSize), `document` — message.document.
    Проверка бесплатная: отсекает заведомо неподходящее до запроса в сеть.
    """
    if sizes:
        return size_error(getattr(pick_photo_size(sizes), "file_size", None))
    if document is None:
        return "Не вижу изображения в этом сообщении."
    mime = (getattr(document, "mime_type", None) or "").lower()
    if mime not in SUPPORTED_MIMES:
        return NOT_IMAGE_TEXT
    return size_error(getattr(document, "file_size", None))
