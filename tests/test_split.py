"""Разбиение длинных ответов под лимит Telegram."""

from __future__ import annotations

import pytest

from chat_bot.bot import TELEGRAM_LIMIT, _send_answer, split_text


def test_short_text_single_chunk() -> None:
    assert split_text("привет", limit=10) == ["привет"]


@pytest.mark.asyncio
async def test_send_answer_delivers_all_chunks_within_telegram_limit() -> None:
    class FakeMessage:
        sent: list[str]

        def __init__(self) -> None:
            self.sent = []

        async def answer(self, text: str, **kwargs: object) -> None:
            self.sent.append(text)

    message = FakeMessage()
    text = "x" * 9000

    await _send_answer(message, text, "")  # type: ignore[arg-type]

    assert len(message.sent) == 3
    assert all(len(chunk) <= TELEGRAM_LIMIT for chunk in message.sent)
    assert "".join(message.sent) == text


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


# ---------- HTML-разметка: чанк не должен ломать теги ----------


def _tags_balanced(chunk: str) -> bool:
    """Все открытые теги в чанке закрыты (Telegram иначе отвергает весь кусок)."""
    import re

    stack: list[str] = []
    for tag in re.findall(r"</?[a-zA-Z][^>]*>", chunk):
        name = re.match(r"</?\s*([a-zA-Z][a-zA-Z0-9]*)", tag)
        if name is None:
            continue
        if tag.startswith("</"):
            if not stack or stack.pop() != name.group(1).lower():
                return False
        elif not tag.endswith("/>"):
            stack.append(name.group(1).lower())
    return not stack


def test_split_does_not_break_tags() -> None:
    """Регресс: `<b>` на границе лимита давал битые чанки.

    Telegram на незакрытом теге отвечает «can't parse entities» и отклоняет
    сообщение целиком, а `_send_answer` откатывается в plain text — то есть
    один разорванный тег убивал разметку всего ответа.
    """
    text = "a" * 40 + "<b>жирный текст длинный</b>" + "b" * 100
    chunks = split_text(text, limit=50)
    assert chunks
    for chunk in chunks:
        assert _tags_balanced(chunk), f"битый чанк: {chunk!r}"
        assert len(chunk) <= 50


def test_split_reopens_tags_in_next_chunk() -> None:
    """Разметка продолжается в следующем чанке, а не обрывается."""
    text = "<pre>" + "\n".join("x" * 40 for _ in range(10)) + "</pre>"
    chunks = split_text(text, limit=120)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.startswith("<pre>"), "тег не переоткрыт"
        assert chunk.endswith("</pre>"), "тег не закрыт"


def test_split_never_cuts_inside_tag() -> None:
    """Разрез внутри `<...>` породил бы битый тег в обоих чанках."""
    text = "<blockquote>" + "y" * 200 + "</blockquote>"
    chunks = split_text(text, limit=60)
    for chunk in chunks:
        assert chunk.count("<blockquote>") == chunk.count("</blockquote>")
        assert "<blockquote" not in chunk.replace("<blockquote>", "")


def test_split_plain_text_unchanged_behavior() -> None:
    """Текст без разметки режется как раньше — по переносам строк."""
    text = "first line\nsecond line\nthird"
    assert split_text(text, limit=15) == ["first line", "second line", "third"]
