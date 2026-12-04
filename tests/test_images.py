"""N1: приём изображений (vision) — подготовка вложений и формат запроса."""

from __future__ import annotations

import base64
import struct
import zlib
from types import SimpleNamespace

import pytest

from chat_bot import keyboards as kb
from chat_bot.compression import build_context, estimate_tokens
from chat_bot.images import (
    MAX_IMAGE_BYTES,
    MAX_PHOTO_WIDTH,
    attachment_error,
    pick_photo_size,
    size_error,
    sniff_mime,
    to_data_url,
)
from chat_bot.messages import MAX_IMAGE_MESSAGES, Message
from chat_bot.models import get_model
from chat_bot.settings import UserSettings
from chat_bot.state import SessionStore


def _png(width: int = 8, height: int = 8) -> bytes:
    raw = b"".join(b"\x00" + bytes((255, 0, 0)) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _photo(width: int, height: int = 10, file_id: str = "f") -> SimpleNamespace:
    return SimpleNamespace(
        file_id=file_id, width=width, height=height, file_size=width * height
    )


# ---------- сигнатура файла ----------


def test_sniff_png() -> None:
    assert sniff_mime(_png()) == "image/png"


def test_sniff_jpeg() -> None:
    assert sniff_mime(b"\xff\xd8\xff\xe0" + b"\x00" * 16) == "image/jpeg"


def test_sniff_webp() -> None:
    data = b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP" + b"\x00" * 8
    assert sniff_mime(data) == "image/webp"


def test_sniff_gif() -> None:
    assert sniff_mime(b"GIF89a" + b"\x00" * 16) == "image/gif"


def test_sniff_text_is_not_image() -> None:
    assert sniff_mime(b"just a text file, not an image") is None


def test_sniff_empty() -> None:
    assert sniff_mime(b"") is None


# ---------- выбор размера снимка ----------


def test_pick_photo_prefers_largest_within_limit() -> None:
    sizes = [_photo(90), _photo(320), _photo(800), _photo(1280)]
    assert pick_photo_size(sizes).width == 1280  # type: ignore[union-attr]


def test_pick_photo_skips_oversized() -> None:
    sizes = [_photo(320), _photo(MAX_PHOTO_WIDTH + 500)]
    assert pick_photo_size(sizes).width == 320  # type: ignore[union-attr]


def test_pick_photo_falls_back_to_smallest_when_all_oversized() -> None:
    sizes = [_photo(MAX_PHOTO_WIDTH + 100), _photo(MAX_PHOTO_WIDTH + 900)]
    assert pick_photo_size(sizes).width == MAX_PHOTO_WIDTH + 100  # type: ignore


def test_pick_photo_empty() -> None:
    assert pick_photo_size([]) is None


# ---------- отказы до скачивания ----------


def test_attachment_error_photo_too_big() -> None:
    photo = SimpleNamespace(width=10, height=10, file_size=MAX_IMAGE_BYTES + 1)
    assert "больше" in (attachment_error([photo], None) or "")


def test_attachment_error_photo_ok() -> None:
    assert attachment_error([_photo(800)], None) is None


def test_attachment_error_document_not_image() -> None:
    doc = SimpleNamespace(mime_type="application/pdf", file_size=1000)
    assert "только изображения" in (attachment_error([], doc) or "")


def test_attachment_error_document_image_ok() -> None:
    doc = SimpleNamespace(mime_type="image/webp", file_size=1000)
    assert attachment_error([], doc) is None


def test_attachment_error_no_attachment() -> None:
    assert attachment_error([], None) is not None


def test_size_error_boundary() -> None:
    assert size_error(MAX_IMAGE_BYTES) is None
    assert size_error(MAX_IMAGE_BYTES + 1) is not None
    assert size_error(None) is None


def test_image_body_fits_20_mb_after_base64() -> None:
    # Лимит RouterAI 20 МБ относится к телу запроса (data-URL в base64, ×4/3).
    # Сырой лимит выведен так, что тело в самом большом допустимом случае <= 20 МБ.
    body_limit = 20_000_000
    biggest = to_data_url(b"\x00" * MAX_IMAGE_BYTES, "image/webp")
    assert len(biggest) <= body_limit
    assert len(biggest) > body_limit - 1_000
    assert "14.9 МБ" in (size_error(MAX_IMAGE_BYTES + 1) or "")


# ---------- data-URL ----------


def test_to_data_url_format() -> None:
    url = to_data_url(b"\x00\x01\x02", "image/png")
    assert url.startswith("data:image/png;base64,")
    payload = url.split(",", 1)[1]
    assert base64.b64decode(payload) == b"\x00\x01\x02"


# ---------- формат сообщения для провайдера ----------


def test_message_without_images_is_plain_string() -> None:
    msg = Message(role="user", content="привет")
    assert msg.as_dict() == {"role": "user", "content": "привет"}


def test_message_with_image_uses_parts() -> None:
    msg = Message(role="user", content="что тут?", images=["data:image/png;base64,AAA"])
    payload = msg.as_dict()
    assert payload["role"] == "user"
    parts = payload["content"]
    assert parts[0] == {"type": "text", "text": "что тут?"}
    assert parts[1]["type"] == "image_url"
    assert parts[1]["image_url"]["url"] == "data:image/png;base64,AAA"


def test_message_image_without_text_has_no_empty_text_part() -> None:
    msg = Message(role="user", content="", images=["data:image/png;base64,AAA"])
    parts = msg.as_dict()["content"]
    assert [p["type"] for p in parts] == ["image_url"]


def test_without_images_keeps_note() -> None:
    msg = Message(role="user", content="смотри", images=["data:image/png;base64,AAA"])
    stripped = msg.without_images()
    assert stripped.images == []
    assert "смотри" in stripped.content
    assert "изображений: 1" in stripped.content


def test_without_images_returns_self_when_no_images() -> None:
    msg = Message(role="user", content="текст")
    assert msg.without_images() is msg


# ---------- сборка контекста ----------


def test_build_context_passes_image_parts() -> None:
    from chat_bot.compression import CompressionState

    history = [
        Message(role="user", content="photo", images=["data:image/png;base64,A"])
    ]
    messages = build_context(CompressionState(), history, "")
    assert messages[0]["content"][1]["type"] == "image_url"


def test_transcript_marks_images() -> None:
    from chat_bot.compression import _transcript

    text = _transcript(
        [Message(role="user", content="", images=["data:image/png;base64,A"])]
    )
    assert "[изображений: 1]" in text


# ---------- оценка токенов ----------


def test_estimate_tokens_counts_images() -> None:
    plain = [Message(role="user", content="")]
    with_image = [Message(role="user", content="", images=["data:image/png;base64,A"])]
    assert estimate_tokens(with_image) > estimate_tokens(plain) + 1000


def test_estimate_tokens_two_images() -> None:
    two = [
        Message(
            role="user",
            content="",
            images=["data:image/png;base64,A", "data:image/png;base64,B"],
        )
    ]
    assert estimate_tokens(two) >= 2 * 1500


# ---------- сессия: картинки не копятся ----------


def _session(max_history: int = 100) -> tuple[SessionStore, object]:
    store = SessionStore(
        defaults=UserSettings(model="anthropic/claude-sonnet-5.5"),
        max_history=max_history,
    )
    return store, store.get(1)


def test_session_add_accepts_images() -> None:
    _, session = _session()
    session.add("user", "фото", 100, images=["data:image/png;base64,A"])  # type: ignore[attr-defined]
    assert session.history[0].images == ["data:image/png;base64,A"]  # type: ignore


def test_session_drops_images_beyond_limit() -> None:
    _, session = _session()
    for i in range(MAX_IMAGE_MESSAGES + 2):
        session.add("user", f"фото {i}", 100, images=[f"data:image/png;base64,{i}"])  # type: ignore[attr-defined]
    with_images = [m for m in session.history if m.images]  # type: ignore[attr-defined]
    assert len(with_images) == MAX_IMAGE_MESSAGES
    # остались самые свежие
    assert with_images[-1].content == f"фото {MAX_IMAGE_MESSAGES + 1}"


# ---------- клавиатура переключения ----------


def test_vision_switch_keyboard_excludes_current() -> None:
    current = get_model("deepseek/deepseek-v4-pro-0813")
    markup = kb.vision_switch_keyboard(current)
    labels = [b.text for row in markup.inline_keyboard for b in row]
    assert current.title not in labels  # type: ignore[union-attr]


def test_vision_switch_keyboard_only_vision_models() -> None:
    markup = kb.vision_switch_keyboard(get_model("deepseek/deepseek-v4-pro-0813"))
    callbacks = [b.callback_data or "" for row in markup.inline_keyboard for b in row]
    from chat_bot.models import MODEL_IDS, MODELS

    for cb in callbacks:
        idx = int(cb.rsplit(":", 1)[1])
        assert MODELS[MODEL_IDS[idx]].capabilities.vision


def test_vision_switch_keyboard_prefers_same_tier() -> None:
    current = get_model("deepseek/deepseek-v4-pro-0813")  # balanced
    markup = kb.vision_switch_keyboard(current)
    first = markup.inline_keyboard[0][0]
    idx = int((first.callback_data or "").rsplit(":", 1)[1])
    from chat_bot.models import MODEL_IDS, MODELS

    assert MODELS[MODEL_IDS[idx]].tier == "balanced"


def test_vision_unsupported_text_mentions_model() -> None:
    model = get_model("deepseek/deepseek-v4-pro-0813")
    assert "DeepSeek V4 Pro" in kb.vision_unsupported_text(model)


# ---------- очистка картинок при смене модели ----------


def test_strip_unusable_images_clears_for_text_only_model() -> None:
    from chat_bot.bot import _strip_unusable_images

    history = [Message(role="user", content="фото", images=["data:image/png;base64,A"])]
    _strip_unusable_images(history, "deepseek/deepseek-v4-pro-0813")
    assert history[0].images == []
    assert "изображений: 1" in history[0].content


def test_strip_unusable_images_keeps_for_vision_model() -> None:
    from chat_bot.bot import _strip_unusable_images

    history = [Message(role="user", content="фото", images=["data:image/png;base64,A"])]
    _strip_unusable_images(history, "anthropic/claude-sonnet-5.5")
    assert history[0].images == ["data:image/png;base64,A"]


@pytest.mark.parametrize("model_id", ["deepseek/deepseek-v4-pro-0813"])
def test_strip_unusable_images_unknown_model_is_safe(model_id: str) -> None:
    from chat_bot.bot import _strip_unusable_images

    history = [Message(role="user", content="фото", images=["data:image/png;base64,A"])]
    _strip_unusable_images(history, "unknown/model")
    assert history[0].images == [] or history[0].images == ["data:image/png;base64,A"]
