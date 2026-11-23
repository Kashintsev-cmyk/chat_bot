"""Экспорт сессий в Markdown: один файл на сессию, имя, секции, сводка."""

from __future__ import annotations

from datetime import UTC, datetime

from chat_bot.compression import CompressionState
from chat_bot.export import render_session_markdown, session_filename
from chat_bot.messages import Message
from chat_bot.settings import UserSettings
from chat_bot.state import NamedSession, Session

NOW = datetime(2026, 11, 16, 9, 30, 5, tzinfo=UTC)


def _session(history: list[Message], summary: str = "") -> Session:
    settings = UserSettings(model="anthropic/claude-sonnet-5.5")
    session = Session(settings=settings, defaults=settings)
    session.history = history
    session.compression = CompressionState()
    session.compression.summary = summary
    return session


def _item(
    sid: str, name: str, history: list[Message] | None = None, summary: str = ""
) -> NamedSession:
    return NamedSession(
        id=sid, name=name, session=_session(history or [], summary=summary)
    )


def test_filename_contains_session_name_id_and_time() -> None:
    item = _item("a1b2", "Про сжатие")
    assert session_filename(item, NOW) == "Про_сжатие_a1b2_20261116_093005.md"


def test_filename_strips_unsafe_characters() -> None:
    item = _item("ff00", "../../etc/passwd: x?")
    name = session_filename(item, NOW)
    assert "/" not in name and ".." not in name.split("_")[0]
    assert name.endswith("_ff00_20261116_093005.md")


def test_filename_fallback_for_empty_name() -> None:
    item = _item("ff00", "   ")
    assert session_filename(item, NOW) == "session_ff00_20261116_093005.md"


def test_render_one_session_with_roles_and_marker() -> None:
    item = _item(
        "a1",
        "Основная",
        [
            Message(role="user", content="Привет"),
            Message(role="assistant", content="Здравствуйте"),
        ],
    )
    text = render_session_markdown(item, active=True, exported_at=NOW)

    assert text.startswith("# Сессия: Основная (активная)\n")
    assert "_Экспортировано: 2026-11-16 09:30:05_" in text
    assert "### 👤 Пользователь\n\nПривет" in text
    assert "### 🤖 Ассистент\n\nЗдравствуйте" in text
    assert text.endswith("\n")


def test_inactive_session_has_no_marker() -> None:
    item = _item("b2", "Вторая")
    text = render_session_markdown(item, active=False, exported_at=NOW)
    assert text.startswith("# Сессия: Вторая\n")
    assert "(активная)" not in text


def test_empty_session_placeholder() -> None:
    text = render_session_markdown(_item("b2", "Пустая"), active=False, exported_at=NOW)
    assert "_Сообщений нет._" in text


def test_compression_summary_as_quote() -> None:
    item = _item(
        "a1",
        "Основная",
        [Message(role="user", content="?")],
        summary="первая строка\n\nвторая строка",
    )
    text = render_session_markdown(item, active=True, exported_at=NOW)

    assert "> **Сводка сжатия:**" in text
    assert "> первая строка" in text
    assert "> вторая строка" in text


def test_empty_message_placeholder() -> None:
    item = _item("a1", "Основная", [Message(role="assistant", content="   ")])
    assert "_(пусто)_" in render_session_markdown(item, active=True, exported_at=NOW)
