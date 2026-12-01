"""Сообщение диалога (общий тип для сессий и сжатия)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Role = Literal["user", "assistant"]

# Сколько последних сообщений могут нести изображения. Картинка в base64 —
# это мегабайты, а история живёт в памяти, поэтому держим только свежие.
MAX_IMAGE_MESSAGES = 2
MAX_FILE_MESSAGES = 1


@dataclass(eq=False)
class Message:
    role: Role
    content: str
    # data-URL вида "data:image/png;base64,..." (см. chat_bot/images.py).
    images: list[str] = field(default_factory=list)
    # RouterAI file content parts нужны только для текущего запроса и не сохраняются.
    file_parts: list[dict[str, Any]] = field(default_factory=list)
    # Время создания, UTC, ISO 8601. None — сообщение из старых записей.
    created_at: str | None = None

    @property
    def has_images(self) -> bool:
        return bool(self.images)

    def as_dict(self) -> dict[str, Any]:
        """Собрать OpenAI сообщение с текстом, картинками и файлами."""
        if not self.images and not self.file_parts:
            return {"role": self.role, "content": self.content}
        parts: list[dict[str, Any]] = []
        if self.content:
            parts.append({"type": "text", "text": self.content})
        for url in self.images:
            parts.append({"type": "image_url", "image_url": {"url": url}})
        parts.extend(self.file_parts)
        return {"role": self.role, "content": parts}

    def without_images(self) -> Message:
        """Копия без картинок: модель без vision не примет их даже в истории."""
        if not self.images:
            return self
        note = f"[приложено изображений: {len(self.images)}]"
        text = f"{self.content}\n{note}".strip() if self.content else note
        return Message(role=self.role, content=text, created_at=self.created_at)
