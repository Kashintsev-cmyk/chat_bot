"""Пакетная обработка альбомов (media_group): несколько фото = ОДИН запрос.

Проблема: Telegram присылает альбом как НЕСКОЛЬКО отдельных Message с общим
`media_group_id`. Без склейки каждый элемент уходил в модель отдельным
вопросом — пользователь отправлял 5 скриншотов, а платил и получал ответы
за 5 запросов (и модель не видела их вместе).

Проверяем: ключ альбома, накопление, дебаунс (одна задача на альбом),
лимит элементов, текст запроса, очистку буфера.
"""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import Any

import pytest

from chat_bot import bot as bot_module
from chat_bot.bot import _ALBUM_MAX_ITEMS, BotApp


def _message(chat_id: int = 42, media_group_id: str | None = None, caption: str = ""):
    """Минимальный двойник aiogram Message для логики альбомов."""
    return SimpleNamespace(
        chat=SimpleNamespace(id=chat_id),
        media_group_id=media_group_id,
        caption=caption,
        answers=[],
        async_answer=_noop,
    )


async def _noop(*args: Any, **kwargs: Any) -> None:
    return None


def _session() -> Any:
    """Двойник сессии: тесты передают его вместо Session (только нужные поля)."""
    return SimpleNamespace(history=[], pending_input=None, settings=None)


@pytest.fixture(autouse=True)
def _clean_albums():
    """Буфер альбомов — модульная переменная, чистим между тестами."""
    bot_module._albums.clear()
    yield
    for buf in bot_module._albums.values():
        if buf.timer is not None:
            buf.timer.cancel()
    bot_module._albums.clear()


# ---------- _album_key ----------


def test_album_key_uses_chat_and_group_id() -> None:
    assert bot_module._album_key(_message(chat_id=7, media_group_id="grp")) == "7:grp"


def test_album_key_none_without_media_group() -> None:
    """Одиночное сообщение — не альбом: запрос уходит сразу."""
    assert bot_module._album_key(_message(media_group_id=None)) is None


# ---------- album_prompt ----------


def test_album_prompt_mentions_count() -> None:
    assert "3 изображений" in bot_module.album_prompt(3)


# ---------- _collect_album_item ----------


async def test_collect_accumulates_images_in_one_buffer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Два фото одного альбома попадают в ОДИН буфер, а не в два запроса."""
    monkeypatch.setattr(bot_module, "_ALBUM_DEBOUNCE_SEC", 3600)
    app = BotApp.__new__(BotApp)
    session = _session()

    msg = _message(media_group_id="g1")
    key = bot_module._album_key(msg)
    assert key is not None

    assert await app._collect_album_item(key, msg, [(b"image-1", "image/png")], session)
    assert await app._collect_album_item(key, msg, [(b"image-2", "image/png")], session)

    buf = bot_module._albums[key]
    assert buf.images == [(b"image-1", "image/png"), (b"image-2", "image/png")]
    assert buf.total == 2


async def test_collect_keeps_first_caption(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bot_module, "_ALBUM_DEBOUNCE_SEC", 3600)
    app = BotApp.__new__(BotApp)
    session = _session()
    key = "42:g2"

    await app._collect_album_item(
        key, _message(caption="первая"), [(b"image-1", "image/png")], session
    )
    await app._collect_album_item(
        key, _message(caption="вторая"), [(b"image-2", "image/png")], session
    )

    assert bot_module._albums[key].caption == "первая"


async def test_collect_rejects_beyond_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Сверх лимита элемент отбрасывается — но не молча (вызывающий скажет)."""
    monkeypatch.setattr(bot_module, "_ALBUM_DEBOUNCE_SEC", 3600)
    monkeypatch.setattr(bot_module, "_ALBUM_MAX_ITEMS", 2)
    app = BotApp.__new__(BotApp)
    session = _session()
    key = "42:g4"

    assert await app._collect_album_item(
        key, _message(), [(b"1", "image/png")], session
    )
    assert await app._collect_album_item(
        key, _message(), [(b"2", "image/png")], session
    )
    assert not await app._collect_album_item(
        key, _message(), [(b"3", "image/png")], session
    )
    assert bot_module._albums[key].total == 2


async def test_collect_starts_debounce_task(monkeypatch: pytest.MonkeyPatch) -> None:
    """Элемент запускает фоновую задачу: без неё альбом бы копился вечно."""
    monkeypatch.setattr(bot_module, "_ALBUM_DEBOUNCE_SEC", 3600)
    app = BotApp.__new__(BotApp)
    session = _session()
    key = "42:g5"

    await app._collect_album_item(key, _message(), [(b"image-1", "image/png")], session)

    timer = bot_module._albums[key].timer
    assert timer is not None
    timer.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await timer


# ---------- _flush_album ----------


async def test_flush_sends_one_request_with_all_images(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ключевое: N изображений уезжают в ОДНОМ вызове _chat."""
    app = BotApp.__new__(BotApp)
    calls: list[dict[str, Any]] = []

    async def fake_send_temp_files(
        message, session, files, text, history_before
    ) -> None:
        calls.append(
            {
                "message": message,
                "session": session,
                "files": files,
                "text": text,
                "history_before": history_before,
            }
        )

    monkeypatch.setattr(app, "_send_temp_files", fake_send_temp_files, raising=False)
    session = _session()
    key = "42:g6"
    msg = _message(media_group_id="g6")
    bot_module._albums[key] = bot_module._AlbumBuffer(
        chat_id=42,
        images=[
            (b"image-1", "image/png"),
            (b"image-2", "image/png"),
            (b"image-3", "image/png"),
        ],
        caption="",
        message=msg,
    )

    await app._flush_album(key, session)

    assert len(calls) == 1, "альбом обязан уйти одной задачей"
    assert calls[0]["files"] == [
        ("image.png", b"image-1", "image/png"),
        ("image.png", b"image-2", "image/png"),
        ("image.png", b"image-3", "image/png"),
    ]
    assert "3 изображений" in calls[0]["text"]
    assert key not in bot_module._albums, "буфер должен очиститься"


async def test_flush_uses_caption_as_question(monkeypatch: pytest.MonkeyPatch) -> None:
    app = BotApp.__new__(BotApp)
    calls: list[dict[str, Any]] = []

    async def fake_send_temp_files(
        message, session, files, text, history_before
    ) -> None:
        calls.append({"text": text, "files": files, "history_before": history_before})

    monkeypatch.setattr(app, "_send_temp_files", fake_send_temp_files, raising=False)
    key = "42:g7"
    bot_module._albums[key] = bot_module._AlbumBuffer(
        chat_id=42,
        images=[(b"image-1", "image/png")],
        caption="Найди ошибку",
        message=_message(media_group_id="g7"),
    )

    await app._flush_album(key, _session())

    assert calls[0]["text"] == "Найди ошибку"


async def test_flush_without_buffer_does_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Отменённый альбом (перезапуск, чистая карта) не должен падать."""
    app = BotApp.__new__(BotApp)
    calls: list[Any] = []

    async def fake_send_temp_files(*args, **kwargs) -> None:
        calls.append(args)

    monkeypatch.setattr(app, "_send_temp_files", fake_send_temp_files, raising=False)

    await app._flush_album("42:nope", _session())

    assert calls == []


def test_album_max_items_is_bounded() -> None:
    """Лимит обязателен: 10 изображений ≈ 16K токенов только на картинки."""
    assert 1 <= _ALBUM_MAX_ITEMS <= 20
