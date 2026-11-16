"""Разбиение длинных ответов под лимит Telegram."""

from __future__ import annotations

import pytest

from chat_bot.bot import split_text


def test_short_text_single_chunk() -> None:
    assert split_text("привет", limit=10) == ["привет"]


def test_empty_text_single_chunk() -> None:
    assert split_text("", limit=10) == [""]


def test_chunks_respect_limit() -> None:
    text = "a" * 25
    chunks = split_text(text, limit=10)
    assert all(len(c) <= 10 for c in chunks)
    assert "".join(chunks) == text


def test_prefers_newline_boundary() -> None:
    text = "first line\nsecond line\nthird"
    chunks = split_text(text, limit=15)
    assert chunks == ["first line", "second line", "third"]


def test_no_chunk_is_lost() -> None:
    text = "\n".join(f"строка {i} " * 3 for i in range(200))
    chunks = split_text(text, limit=100)
    assert all(len(c) <= 100 for c in chunks)
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")


def test_invalid_limit() -> None:
    with pytest.raises(ValueError):
        split_text("x", limit=0)
