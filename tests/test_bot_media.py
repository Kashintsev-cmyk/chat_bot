"""N1: сценарий обработки фото в боте (фейковый Telegram, без сети)."""

from __future__ import annotations

import io
import struct
import zlib
from types import SimpleNamespace
from typing import Any

import pytest

from chat_bot.bot import DEFAULT_IMAGE_PROMPT, BotApp
from chat_bot.config import Settings
from chat_bot.images import MAX_IMAGE_BYTES
from chat_bot.llm import Completion, LLMError
from chat_bot.models import get_model
from chat_bot.settings import UserSettings
from chat_bot.state import SessionStore

UID = 201821839


def _png() -> bytes:
    raw = b"".join(b"\x00" + bytes((255, 0, 0)) * 8 for _ in range(8))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class FakeBot:
    def __init__(self, payload: bytes | None = None, *, fail: bool = False) -> None:
        self.payload = payload
        self.fail = fail
        self.downloads: list[Any] = []

    async def download(self, file: Any) -> io.BytesIO:
        self.downloads.append(file)
        if self.fail:
            raise RuntimeError("telegram недоступен")
        return io.BytesIO(self.payload or b"")


class FakeMessage:
    """Минимальный Message: только то, что трогает _on_media/_chat."""

    def __init__(
        self,
        *,
        text: str | None = None,
        caption: str | None = None,
        photo: list[Any] | None = None,
        document: Any | None = None,
        bot: FakeBot | None = None,
        user_id: int = UID,
        chat_id: int | None = None,
    ) -> None:
        self.text = text
        self.caption = caption
        self.photo = photo or []
        self.document = document
        self.bot = bot or FakeBot()
        self.from_user = SimpleNamespace(id=user_id)
        # В личке chat_id совпадает с user_id — так и по умолчанию.
        self.chat = SimpleNamespace(id=user_id if chat_id is None else chat_id)
        self.answers: list[tuple[str, Any]] = []

    async def answer(self, text: str, **kwargs: Any) -> FakeMessage:
        self.answers.append((text, kwargs.get("reply_markup")))
        return self

    async def edit_text(self, text: str, **kwargs: Any) -> None:
        self.answers.append((text, kwargs.get("reply_markup")))

    async def delete(self) -> None:
        return None

    @property
    def sent(self) -> list[str]:
        return [text for text, _ in self.answers]


class FakeLLM:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.uploads: list[tuple[str, bytes, str]] = []
        self.deleted_files: list[str] = []

    async def complete(self, **kwargs: Any) -> Completion:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return Completion(text="Красный", input_tokens=10, output_tokens=2, cost=0.5)

    async def upload_file(self, filename: str, data: bytes, mime_type: str) -> str:
        self.uploads.append((filename, data, mime_type))
        return "rai_file_test"

    async def delete_file(self, file_id: str) -> None:
        self.deleted_files.append(file_id)

    async def close(self) -> None:
        return None


def _settings() -> Settings:
    return Settings(
        bot_token="1:x",
        routerai_api_key="k",
        default_model="anthropic/claude-sonnet-5.5",
        allowed_user_ids=frozenset({UID}),
    )


def _app(
    llm: FakeLLM, model: str = "anthropic/claude-sonnet-5.5"
) -> tuple[BotApp, SessionStore]:
    store = SessionStore(defaults=UserSettings(model=model), max_history=100)
    return BotApp(_settings(), store, llm), store  # type: ignore[arg-type]


def _photo(width: int = 800) -> SimpleNamespace:
    return SimpleNamespace(file_id="f1", width=width, height=600, file_size=120_000)


# ---------- фото ----------


@pytest.mark.asyncio
async def test_photo_sent_to_model() -> None:
    llm = FakeLLM()
    app, store = _app(llm)
    msg = FakeMessage(photo=[_photo()], bot=FakeBot(_png()))

    await app._on_media(msg)  # type: ignore[arg-type]

    assert llm.calls, "запрос к модели не ушёл"
    payload = llm.calls[0]["messages"]
    user_parts = payload[-1]["content"]
    assert user_parts[0] == {"type": "text", "text": DEFAULT_IMAGE_PROMPT}
    assert user_parts[1] == {
        "type": "file",
        "file": {"file_id": "rai_file_test"},
    }
    assert llm.uploads == [("image.png", _png(), "image/png")]
    assert llm.deleted_files == ["rai_file_test"]
    assert "Красный" in msg.sent[-1]


@pytest.mark.asyncio
async def test_photo_caption_becomes_question() -> None:
    llm = FakeLLM()
    app, _ = _app(llm)
    msg = FakeMessage(caption="Что за зверь?", photo=[_photo()], bot=FakeBot(_png()))

    await app._on_media(msg)  # type: ignore[arg-type]

    parts = llm.calls[0]["messages"][-1]["content"]
    assert parts[0]["text"] == "Что за зверь?"


@pytest.mark.asyncio
async def test_photo_is_temporary_and_not_stored_in_history() -> None:
    llm = FakeLLM()
    app, store = _app(llm)
    msg = FakeMessage(photo=[_photo()], bot=FakeBot(_png()))

    await app._on_media(msg)  # type: ignore[arg-type]

    session = store.get(UID)
    assert len(session.history) == 2
    assert not session.history[0].has_images
    assert session.history[0].file_parts == []
    assert (
        "вложения были приложены только к предыдущему запросу"
        in session.history[0].content
    )
    assert session.history[1].content == "Красный"


@pytest.mark.asyncio
async def test_photo_download_failure_is_reported() -> None:
    llm = FakeLLM()
    app, store = _app(llm)
    msg = FakeMessage(photo=[_photo()], bot=FakeBot(_png(), fail=True))

    await app._on_media(msg)  # type: ignore[arg-type]

    assert not llm.calls
    assert any("Не удалось получить изображение" in t for t in msg.sent)
    assert store.get(UID).history == []


@pytest.mark.asyncio
async def test_photo_unknown_signature_rejected() -> None:
    llm = FakeLLM()
    app, _ = _app(llm)
    msg = FakeMessage(photo=[_photo()], bot=FakeBot(b"not an image at all"))

    await app._on_media(msg)  # type: ignore[arg-type]

    assert not llm.calls
    assert any("Не удалось получить изображение" in t for t in msg.sent)


@pytest.mark.asyncio
async def test_photo_too_large_rejected_before_download() -> None:
    llm = FakeLLM()
    app, _ = _app(llm)
    bot = FakeBot(_png())
    big = SimpleNamespace(
        file_id="f", width=800, height=600, file_size=MAX_IMAGE_BYTES + 1
    )
    msg = FakeMessage(photo=[big], bot=bot)

    await app._on_media(msg)  # type: ignore[arg-type]

    assert not bot.downloads, "скачивать не должны были"
    assert any("больше" in t for t in msg.sent)


# ---------- модель без vision ----------


@pytest.mark.asyncio
async def test_text_only_model_returns_keyboard_switch() -> None:
    llm = FakeLLM()
    app, _ = _app(llm, model="deepseek/deepseek-v4-pro-0813")
    bot = FakeBot(_png())
    msg = FakeMessage(photo=[_photo()], bot=bot)

    await app._on_media(msg)  # type: ignore[arg-type]

    assert not llm.calls
    assert not bot.downloads
    text, markup = msg.answers[-1]
    assert "не принимает изображения" in text
    assert markup is not None and markup.inline_keyboard


@pytest.mark.asyncio
async def test_text_only_model_switch_leads_to_vision_model() -> None:
    llm = FakeLLM()
    app, _ = _app(llm, model="deepseek/deepseek-v4-pro-0813")
    msg = FakeMessage(photo=[_photo()], bot=FakeBot(_png()))

    await app._on_media(msg)  # type: ignore[arg-type]

    _, markup = msg.answers[-1]
    from chat_bot.models import MODEL_IDS

    cb = markup.inline_keyboard[0][0].callback_data
    idx = int(cb.rsplit(":", 1)[1])
    assert get_model(MODEL_IDS[idx]).capabilities.vision  # type: ignore[union-attr]


# ---------- документ ----------


@pytest.mark.asyncio
async def test_document_image_accepted() -> None:
    llm = FakeLLM()
    app, _ = _app(llm)
    doc = SimpleNamespace(file_id="d1", mime_type="image/png", file_size=1000)
    msg = FakeMessage(document=doc, bot=FakeBot(_png()))

    await app._on_media(msg)  # type: ignore[arg-type]

    assert llm.calls


@pytest.mark.asyncio
async def test_pdf_document_sent_inline() -> None:
    llm = FakeLLM()
    app, _ = _app(llm)
    doc = SimpleNamespace(
        file_id="d1",
        file_name="report.pdf",
        mime_type="application/pdf",
        file_size=1000,
    )
    msg = FakeMessage(document=doc, bot=FakeBot(b"%PDF-1.4"))

    await app._on_media(msg)  # type: ignore[arg-type]

    assert llm.calls
    assert llm.calls[0]["messages"][-1]["content"][-1]["type"] == "file"


@pytest.mark.asyncio
async def test_markdown_document_sent_as_text() -> None:
    llm = FakeLLM()
    app, store = _app(llm)
    doc = SimpleNamespace(
        file_id="d1", file_name="notes.md", mime_type="text/markdown", file_size=16
    )
    msg = FakeMessage(
        document=doc, bot=FakeBot(b"# Hello" + bytes((10, 10)) + b"world")
    )

    await app._on_media(msg)  # type: ignore[arg-type]

    assert llm.calls
    prompt = llm.calls[0]["messages"][-1]["content"]
    assert "Содержимое файла «notes.md» (UTF-8)" in prompt
    assert "# Hello" in prompt
    assert store.get(UID).history[0].file_parts == []


@pytest.mark.asyncio
async def test_pdf_document_sent_inline_to_model_without_file_modality() -> None:
    llm = FakeLLM()
    app, store = _app(llm, model="deepseek/deepseek-v4-pro-0813")
    doc = SimpleNamespace(
        file_id="d1", file_name="report.pdf", mime_type="application/pdf", file_size=20
    )
    msg = FakeMessage(
        caption="Summarize", document=doc, bot=FakeBot(b"%PDF-1.7\\nbody")
    )

    await app._on_media(msg)  # type: ignore[arg-type]

    assert llm.calls
    payload = llm.calls[0]["messages"][-1]["content"]
    assert payload[0] == {"type": "text", "text": "Summarize"}
    assert payload[1] == {"type": "file", "file": {"file_id": "rai_file_test"}}
    assert llm.uploads[0][0] == "report.pdf"
    assert llm.deleted_files == ["rai_file_test"]
    assert store.get(UID).history[0].file_parts == []


@pytest.mark.asyncio
async def test_office_document_uploaded_and_temporary_file_deleted() -> None:
    import zipfile

    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")

    llm = FakeLLM()
    app, store = _app(llm)
    data = archive_buffer.getvalue()
    doc = SimpleNamespace(
        file_id="d1",
        file_name="report.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        file_size=len(data),
    )
    msg = FakeMessage(document=doc, bot=FakeBot(data))

    await app._on_media(msg)  # type: ignore[arg-type]

    assert llm.uploads == [("report.docx", data, "application/zip")]
    payload = llm.calls[0]["messages"][-1]["content"]
    assert payload[-1] == {"type": "file", "file": {"file_id": "rai_file_test"}}
    assert llm.deleted_files == ["rai_file_test"]
    assert store.get(UID).history[0].file_parts == []
    assert "только к предыдущему запросу" in store.get(UID).history[0].content


@pytest.mark.asyncio
async def test_office_document_accepted_without_file_modality() -> None:
    import zipfile

    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")

    data = archive_buffer.getvalue()
    llm = FakeLLM()
    app, _ = _app(llm, model="deepseek/deepseek-v4-pro-0813")
    doc = SimpleNamespace(
        file_id="d1",
        file_name="report.docx",
        mime_type="application/octet-stream",
        file_size=len(data),
    )
    msg = FakeMessage(document=doc, bot=FakeBot(data))

    await app._on_media(msg)  # type: ignore[arg-type]

    assert llm.uploads == [("report.docx", data, "application/zip")]
    assert llm.calls
    assert llm.calls[0]["messages"][-1]["content"][-1] == {
        "type": "file",
        "file": {"file_id": "rai_file_test"},
    }
    assert llm.deleted_files == ["rai_file_test"]


@pytest.mark.asyncio
async def test_pdf_failure_still_clears_transient_file_parts() -> None:
    llm = FakeLLM(error=LLMError("boom"))
    app, store = _app(llm)
    doc = SimpleNamespace(
        file_id="d1", file_name="report.pdf", mime_type="application/pdf", file_size=20
    )
    msg = FakeMessage(document=doc, bot=FakeBot(b"%PDF-1.7\\nbody"))

    await app._on_media(msg)  # type: ignore[arg-type]

    assert store.get(UID).history == []
    assert any("Не удалось получить ответ" in text for text in msg.sent)


@pytest.mark.asyncio
async def test_other_user_denied() -> None:
    llm = FakeLLM()
    app, _ = _app(llm)
    msg = FakeMessage(photo=[_photo()], bot=FakeBot(_png()), user_id=999)

    await app._on_media(msg)  # type: ignore[arg-type]

    assert not llm.calls
    assert msg.sent == ["Доступ закрыт."]


# ---------- ошибка модели: история откатывается ----------


@pytest.mark.asyncio
async def test_llm_error_rolls_back_history_with_images() -> None:
    llm = FakeLLM(error=LLMError("boom"))
    app, store = _app(llm)
    store.get(UID).add("user", "старое", 100)
    msg = FakeMessage(photo=[_photo()], bot=FakeBot(_png()))

    await app._on_media(msg)  # type: ignore[arg-type]

    session = store.get(UID)
    assert [m.content for m in session.history] == ["старое"]
    assert any("Не удалось получить ответ" in t for t in msg.sent)


# ---------- картинки в истории и text-only модель ----------


@pytest.mark.asyncio
async def test_switch_to_text_only_model_strips_history_images() -> None:
    llm = FakeLLM()
    app, store = _app(llm)
    msg = FakeMessage(photo=[_photo()], bot=FakeBot(_png()))
    await app._on_media(msg)  # type: ignore[arg-type]
    assert not store.get(UID).history[0].has_images

    # Пользователь переключился на модель без vision и пишет текст.
    store.get(UID).settings.model = "deepseek/deepseek-v4-pro-0813"
    await app._chat(FakeMessage(), store.get(UID), "а теперь текстом")  # type: ignore[arg-type]

    payload = llm.calls[-1]["messages"]
    for message in payload:
        assert isinstance(message["content"], str), "image-part ушёл в text-only модель"


@pytest.mark.asyncio
async def test_vision_model_followup_does_not_resend_temporary_photo() -> None:
    llm = FakeLLM()
    app, store = _app(llm)
    await app._on_media(FakeMessage(photo=[_photo()], bot=FakeBot(_png())))  # type: ignore[arg-type]

    await app._chat(FakeMessage(), store.get(UID), "и что дальше?")  # type: ignore[arg-type]

    payload = llm.calls[-1]["messages"]
    assert all(isinstance(message["content"], str) for message in payload)
