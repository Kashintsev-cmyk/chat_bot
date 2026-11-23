from __future__ import annotations

import io
import zipfile

import pytest

from chat_bot.documents import (
    MAX_DOCUMENT_BYTES,
    DocumentError,
    document_attachment_error,
    document_file_part,
    format_text_document,
    pdf_file_part,
    prepare_document,
)


def _office_file(member: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(member, "<document/>")
    return buffer.getvalue()


def test_prepare_markdown_as_utf8_text() -> None:
    document = prepare_document("notes.md", b"# Hello\n\nworld")
    assert document.text == "# Hello\n\nworld"
    assert format_text_document(document.filename, document.text) == (
        "Содержимое файла «notes.md» (UTF-8):\n\n# Hello\n\nworld"
    )


@pytest.mark.parametrize(
    ("filename", "payload"),
    [
        ("table.csv", b"a,b\n1,2"),
        ("data.json", b'{"ok": true}'),
        ("readme.txt", b"plain text"),
        ("code.py", b"print(1)"),
    ],
)
def test_prepare_supported_utf8_text(filename: str, payload: bytes) -> None:
    assert prepare_document(filename, payload).text is not None


def test_prepare_pdf_and_build_inline_file_part() -> None:
    document = prepare_document("report.pdf", b"%PDF-1.7\nbody")
    part = pdf_file_part(document)
    assert part["type"] == "file"
    file = part["file"]
    assert isinstance(file, dict)
    assert file["filename"] == "report.pdf"
    assert file["file_data"].startswith("data:application/pdf;base64,")


@pytest.mark.parametrize(
    ("filename", "member"),
    [
        ("report.docx", "word/document.xml"),
        ("data.xlsx", "xl/workbook.xml"),
        ("slides.pptx", "ppt/presentation.xml"),
    ],
)
def test_prepare_office_file(filename: str, member: str) -> None:
    document = prepare_document(filename, _office_file(member))
    assert document.is_office
    assert document.text is None


def test_office_file_id_part() -> None:
    assert document_file_part("rai_file_test") == {
        "type": "file",
        "file": {"file_id": "rai_file_test"},
    }


def test_reject_unknown_format_and_invalid_text_encoding() -> None:
    with pytest.raises(DocumentError, match="не поддерживается"):
        prepare_document("archive.zip", b"PK\x03\x04")
    with pytest.raises(DocumentError, match="UTF-8"):
        prepare_document("text.md", b"\xff")


def test_reject_invalid_pdf_and_office_signature() -> None:
    with pytest.raises(DocumentError, match="PDF"):
        prepare_document("file.pdf", b"not pdf")
    with pytest.raises(DocumentError, match="Office"):
        prepare_document("file.docx", b"not zip")


def test_reject_size_above_limit_and_empty_text() -> None:
    with pytest.raises(DocumentError, match="10 МБ"):
        prepare_document("large.txt", b"x" * (MAX_DOCUMENT_BYTES + 1))
    with pytest.raises(DocumentError, match="пустой"):
        prepare_document("empty.md", b" \n")


def test_attachment_validation_uses_filename_and_size() -> None:
    assert document_attachment_error("notes.md", 100) is None
    assert "не поддерживается" in (document_attachment_error("archive.zip", 100) or "")
    assert "10 МБ" in (
        document_attachment_error("big.pdf", MAX_DOCUMENT_BYTES + 1) or ""
    )


def test_filename_is_reduced_to_safe_basename() -> None:
    document = prepare_document("../../private/notes.md", b"safe")
    assert document.filename == "notes.md"
