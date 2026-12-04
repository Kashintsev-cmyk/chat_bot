"""SSOT вложений: лимиты, форматирование размеров, согласованность с веб-клиентом."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from chat_bot.attachment_policy import (
    MAX_IMAGE_BODY_BYTES,
    MAX_IMAGE_BYTES,
    MAX_INLINE_TEXT_CHARS,
    accept_attribute,
    megabytes,
)
from chat_bot.documents import DocumentError, prepare_document
from chat_bot.images import to_data_url

INDEX_HTML = Path(__file__).resolve().parents[1] / "chat_bot" / "web" / "index.html"


def test_image_body_limit_holds_for_largest_allowed_file() -> None:
    body = to_data_url(b"\x00" * MAX_IMAGE_BYTES, "image/webp")
    assert len(body) <= MAX_IMAGE_BODY_BYTES
    assert len(body) > MAX_IMAGE_BODY_BYTES - 1_000


def test_megabytes_rounds_down_to_tenth() -> None:
    assert megabytes(25_000_000) == "25 МБ"
    assert megabytes(32_000_000) == "32 МБ"
    assert megabytes(MAX_IMAGE_BYTES) == "14.9 МБ"


def test_inline_text_at_limit_is_accepted() -> None:
    data = ("a" * MAX_INLINE_TEXT_CHARS).encode("utf-8")
    doc = prepare_document("big.txt", data)
    assert doc.text is not None
    assert len(doc.text) == MAX_INLINE_TEXT_CHARS


def test_inline_text_over_limit_is_rejected() -> None:
    data = ("a" * (MAX_INLINE_TEXT_CHARS + 1)).encode("utf-8")
    with pytest.raises(DocumentError, match="символов"):
        prepare_document("big.txt", data)


def test_web_accept_matches_policy() -> None:
    """index.html — статичный fallback до /api/config; набор должен совпадать с SSOT."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    match = re.search(r'id="file-input"[^>]*?accept="([^"]+)"', html, re.S)
    assert match is not None
    html_accept = set(match.group(1).split(","))
    assert html_accept == set(accept_attribute().split(","))
