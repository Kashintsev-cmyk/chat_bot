"""Подготовка документов для RouterAI Chat Completions."""

from __future__ import annotations

import base64
import io
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

from chat_bot.attachment_policy import (
    DOCUMENT_EXTENSIONS,
    MAX_DOCUMENT_BYTES,
    MAX_INLINE_TEXT_CHARS,
    TEXT_EXTENSIONS,
    megabytes,
)

OFFICE_CONTENT = {
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
    ".pptx": "ppt/presentation.xml",
}

__all__ = [
    "DOCUMENT_EXTENSIONS",
    "MAX_DOCUMENT_BYTES",
    "OFFICE_CONTENT",
    "TEXT_EXTENSIONS",
    "DocumentError",
    "PreparedDocument",
    "document_attachment_error",
    "document_file_part",
    "format_text_document",
    "pdf_file_part",
    "prepare_document",
]


def document_attachment_error(filename: str | None, size: int | None) -> str | None:
    """Проверить имя и заявленный размер документа до скачивания."""
    safe_name = PurePosixPath((filename or "").replace("\\", "/")).name
    if PurePosixPath(safe_name.lower()).suffix not in DOCUMENT_EXTENSIONS:
        return (
            "Формат документа не поддерживается. Принимаются PDF, DOCX, XLSX, "
            "PPTX, Markdown и UTF-8 файлы TXT, JSON, CSV, TSV, NDJSON, XML, "
            "HTML, SVG, YAML и исходный код."
        )
    if size is not None and size > MAX_DOCUMENT_BYTES:
        return (
            f"Документ больше {megabytes(MAX_DOCUMENT_BYTES)}. "
            "Уменьшите его и отправьте снова."
        )
    return None


class DocumentError(ValueError):
    """Вложение не поддерживается или повреждено."""


@dataclass(frozen=True)
class PreparedDocument:
    filename: str
    data: bytes
    text: str | None = None
    mime_type: str = "application/octet-stream"

    @property
    def is_pdf(self) -> bool:
        return self.filename.lower().endswith(".pdf")

    @property
    def is_office(self) -> bool:
        return PurePosixPath(self.filename.lower()).suffix in OFFICE_CONTENT


def prepare_document(filename: str | None, data: bytes) -> PreparedDocument:
    """Проверить имя, размер и содержимое; текстовые документы декодировать UTF-8."""
    safe_name = PurePosixPath((filename or "document.txt").replace("\\", "/")).name
    suffix = PurePosixPath(safe_name.lower()).suffix
    if suffix not in DOCUMENT_EXTENSIONS:
        raise DocumentError(
            "Формат документа не поддерживается. Принимаются PDF, DOCX, XLSX, "
            "PPTX, Markdown и UTF-8 файлы TXT, JSON, CSV, TSV, NDJSON, XML, "
            "HTML, SVG, YAML и исходный код."
        )
    if not data:
        raise DocumentError("Документ пустой или не удалось его прочитать.")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise DocumentError(
            f"Документ больше {megabytes(MAX_DOCUMENT_BYTES)}. "
            "Уменьшите его и отправьте снова."
        )

    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise DocumentError("Файл с расширением PDF не похож на PDF-документ.")
        return PreparedDocument(safe_name, data, mime_type="application/pdf")

    if suffix in OFFICE_CONTENT:
        if not data.startswith(b"PK\x03\x04"):
            raise DocumentError("Файл Office повреждён или имеет неверный формат.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
        except (OSError, zipfile.BadZipFile) as exc:
            raise DocumentError(
                "Файл Office повреждён или имеет неверный формат."
            ) from exc
        if "[Content_Types].xml" not in names or OFFICE_CONTENT[suffix] not in names:
            raise DocumentError("Расширение не соответствует формату документа Office.")
        return PreparedDocument(safe_name, data, mime_type="application/zip")

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentError(
            "Текстовые документы должны быть в кодировке UTF-8."
        ) from exc
    if not text.strip():
        raise DocumentError("Текстовый документ пустой.")
    # Текст уходит в промпт целиком и не подрезается сжатием истории.
    if len(text) > MAX_INLINE_TEXT_CHARS:
        raise DocumentError(
            f"Текст длиннее {MAX_INLINE_TEXT_CHARS // 1000} тыс. символов. "
            "Сократите файл или разбейте его на части."
        )
    return PreparedDocument(safe_name, data, text=text, mime_type="text/plain")


def pdf_file_part(document: PreparedDocument) -> dict[str, object]:
    """RouterAI inline PDF part для моделей с file modality и без неё."""
    encoded = base64.b64encode(document.data).decode("ascii")
    return {
        "type": "file",
        "file": {
            "filename": document.filename,
            "file_data": f"data:application/pdf;base64,{encoded}",
        },
    }


def document_file_part(file_id: str) -> dict[str, object]:
    """RouterAI Chat Completions content block для Files API file id."""
    return {"type": "file", "file": {"file_id": file_id}}


def format_text_document(filename: str, text: str) -> str:
    """Добавить читаемую границу вокруг извлечённого файла в пользовательский ввод."""
    return f"Содержимое файла «{filename}» (UTF-8):\n\n{text}"
