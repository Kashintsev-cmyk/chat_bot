"""Temporary RouterAI Files API uploads used for one request only."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from chat_bot.documents import document_file_part

if TYPE_CHECKING:
    from chat_bot.llm import LLMClient

logger = logging.getLogger(__name__)


@asynccontextmanager
async def uploaded_file_parts(
    llm: LLMClient,
    files: Sequence[tuple[str, bytes, str]],
) -> AsyncIterator[list[dict[str, object]]]:
    """Upload files and always delete every successfully-created temporary id."""
    file_ids: list[str] = []
    try:
        for filename, data, mime_type in files:
            file_ids.append(await llm.upload_file(filename, data, mime_type))
        yield [document_file_part(file_id) for file_id in file_ids]
    finally:
        for file_id in file_ids:
            try:
                await llm.delete_file(file_id)
            except Exception:
                logger.warning(
                    "не удалось удалить временный файл RouterAI", exc_info=True
                )
