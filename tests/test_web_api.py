"""Тесты веб API: allowlist, cookie/CSRF и полный ответ."""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

from fastapi.testclient import TestClient

from chat_bot.attachment_policy import (
    MAX_DOCUMENT_BYTES,
    MAX_FILES_PER_REQUEST,
    MAX_IMAGE_BYTES,
    MAX_INLINE_TEXT_CHARS,
    MAX_TOTAL_ATTACHMENT_BYTES,
)
from chat_bot.bot import BotApp
from chat_bot.config import Settings
from chat_bot.llm import Completion
from chat_bot.settings import UserSettings
from chat_bot.state import SessionStore
from chat_bot.web_api import CSRF_COOKIE, EXPECTED_ORIGIN, create_web_app

BOT_TOKEN = "123456:secret-token"
ALLOWED_UID = 201821839
MODEL = "anthropic/claude-sonnet-5.5"


class FakeLLM:
    def __init__(self, text: str) -> None:
        self.text = text
        self.uploads: list[tuple[str, bytes, str]] = []
        self.deleted: list[str] = []

    async def complete(self, **kwargs: Any) -> Completion:
        return Completion(text=self.text)

    async def upload_file(self, filename: str, data: bytes, mime_type: str) -> str:
        self.uploads.append((filename, data, mime_type))
        return f"file-{len(self.uploads)}"

    async def delete_file(self, file_id: str) -> None:
        self.deleted.append(file_id)

    async def close(self) -> None:
        return None


def _signed_login(user_id: int) -> dict[str, str | int]:
    fields: dict[str, str | int] = {
        "id": user_id,
        "auth_date": int(time.time()),
        "first_name": "Тест",
    }
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret_key = hashlib.sha256(BOT_TOKEN.encode()).digest()
    signature = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
    return {**fields, "hash": signature}


def _client(
    answer: str = "готово",
    llm: FakeLLM | None = None,
    model: str = MODEL,
) -> TestClient:
    settings = Settings(
        bot_token=BOT_TOKEN,
        routerai_api_key="test-key",
        default_model=model,
        allowed_user_ids=frozenset({ALLOWED_UID}),
        web_bot_username="thisis_chat_bot",
        web_session_secret="test-web-session-secret",
    )
    store = SessionStore(
        defaults=UserSettings(model=model),
        max_history=0,
    )
    bot_app = BotApp(settings, store, llm or FakeLLM(answer))  # type: ignore[arg-type]
    return TestClient(
        create_web_app(settings, bot_app),
        base_url="https://chat.free-example.online",
    )


def _login(client: TestClient, user_id: int = ALLOWED_UID) -> None:
    response = client.post(
        "/api/auth/telegram",
        json={"data": _signed_login(user_id)},
        headers={"Origin": EXPECTED_ORIGIN},
    )
    assert response.status_code == 200


def test_chat_requires_login() -> None:
    client = _client()

    response = client.post(
        "/api/chat",
        json={"message": "привет"},
        headers={"Origin": EXPECTED_ORIGIN},
    )

    assert response.status_code == 401


def test_telegram_login_rejects_user_outside_allowlist() -> None:
    client = _client()

    response = client.post(
        "/api/auth/telegram",
        json={"data": _signed_login(ALLOWED_UID + 1)},
        headers={"Origin": EXPECTED_ORIGIN},
    )

    assert response.status_code == 403


def test_chat_requires_csrf_token() -> None:
    client = _client()
    _login(client)

    response = client.post(
        "/api/chat",
        json={"message": "привет"},
        headers={"Origin": EXPECTED_ORIGIN},
    )

    assert response.status_code == 403


def test_chat_returns_full_answer() -> None:
    answer = "полный ответ " * 2_000
    client = _client(answer)
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf

    response = client.post(
        "/api/chat",
        json={"message": "покажи полный ответ"},
        headers={
            "Origin": EXPECTED_ORIGIN,
            "X-CSRF-Token": csrf,
        },
    )

    assert response.status_code == 200
    assert response.json()["text"] == answer
    assert len(response.json()["text"]) > 20_000


def test_chat_rejects_wrong_origin() -> None:
    client = _client()
    _login(client)

    response = client.post(
        "/api/chat",
        json={"message": "привет"},
        headers={"Origin": "https://attacker.example"},
    )

    assert response.status_code == 403


def test_web_assets_are_served() -> None:
    client = _client()

    assert client.get("/").status_code == 200
    index = client.get("/")
    assert "Чат без забот" in index.text
    assert index.headers["cache-control"] == "no-cache"
    stylesheet = client.get("/style.css")
    assert stylesheet.status_code == 200
    assert stylesheet.headers["cache-control"] == "no-cache"
    assert ".message.assistant :not(pre) > code" in stylesheet.text
    assert ".message.assistant pre code" in stylesheet.text
    assert "(display-mode: standalone)" in stylesheet.text
    assert "padding-bottom: 0;" in stylesheet.text
    assert "height: calc(100dvh + 20px);" not in stylesheet.text
    javascript = client.get("/app.js")
    assert javascript.status_code == 200
    assert javascript.headers["cache-control"] == "no-cache"
    assert 'href="/vendor/prism-vsc-dark-plus.min.css"' in index.text
    assert (
        '<link rel="icon" type="image/svg+xml" href="/icons/brand-star.svg">'
        in index.text
    )
    assert 'src="/icons/brand-star.svg"' in index.text
    prism_script = '<script src="/vendor/prism.min.js" data-manual defer></script>'
    import re

    app_script = re.search(
        r'<script src="/app\.js\?v=[\w.-]+" defer></script>',
        index.text,
    )
    assert prism_script in index.text
    assert app_script is not None
    assert index.text.index(prism_script) < app_script.start()

    prism_js = client.get("/vendor/prism.min.js")
    assert prism_js.status_code == 200
    assert prism_js.headers["content-type"].startswith("application/javascript")
    assert prism_js.headers["cache-control"] == "no-cache"
    assert "highlightElement" in prism_js.text

    prism_theme = client.get("/vendor/prism-vsc-dark-plus.min.css")
    assert prism_theme.status_code == 200
    assert prism_theme.headers["content-type"].startswith("text/css")
    assert prism_theme.headers["cache-control"] == "no-cache"
    assert ".token.keyword" in prism_theme.text
    assert client.get("/vendor/not-allowlisted.js").status_code == 404

    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert manifest.headers["cache-control"] == "no-cache"
    assert manifest.json()["display"] == "standalone"

    star_icon = client.get("/icons/brand-star.svg")
    assert star_icon.status_code == 200
    assert star_icon.headers["content-type"] == "image/svg+xml"
    assert b"<svg" in star_icon.content

    icon = client.get("/icons/apple-touch-icon-180.png")
    assert icon.status_code == 200
    assert icon.headers["content-type"] == "image/png"
    assert icon.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert client.get("/icons/not-an-icon.png").status_code == 404


def test_chat_reply_is_available_in_reloaded_history() -> None:
    answer = "ответ целиком " * 2_000
    client = _client(answer)
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf
    headers = {"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf}

    response = client.post(
        "/api/chat",
        json={"message": "проверка общей истории"},
        headers=headers,
    )
    history = client.get("/api/history")

    assert response.status_code == 200
    assert response.json()["text"] == answer
    assert history.status_code == 200
    assert history.json()["messages"][-2]["content"] == "проверка общей истории"
    assert history.json()["messages"][-1]["content"] == answer


def test_web_can_create_and_switch_sessions() -> None:
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf
    headers = {"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf}

    original_id = client.get("/api/sessions").json()["active_id"]
    first_chat = client.post(
        "/api/chat",
        json={"message": "сообщение первой сессии"},
        headers=headers,
    )
    assert first_chat.status_code == 200

    created = client.post(
        "/api/sessions",
        json={"name": "Веб-сессия"},
        headers=headers,
    )
    assert created.status_code == 200
    new_id = created.json()["id"]
    assert created.json()["name"] == "Веб-сессия"
    assert client.get("/api/history").json()["messages"] == []

    repeated = client.post("/api/sessions", json={}, headers=headers)
    assert repeated.status_code == 200
    assert repeated.json()["id"] == new_id
    assert len(client.get("/api/sessions").json()["sessions"]) == 2

    second_chat = client.post(
        "/api/chat",
        json={"message": "сообщение второй сессии"},
        headers=headers,
    )
    assert second_chat.status_code == 200

    listed = client.get("/api/sessions").json()
    assert len(listed["sessions"]) == 2
    assert listed["active_id"] == new_id

    switched = client.post(
        "/api/sessions/select",
        json={"session_id": original_id},
        headers=headers,
    )
    assert switched.status_code == 200
    assert switched.json()["id"] == original_id

    history = client.get("/api/history").json()
    contents = [message["content"] for message in history["messages"]]
    assert "сообщение первой сессии" in contents
    assert "сообщение второй сессии" not in contents


def test_session_mutation_requires_csrf() -> None:
    client = _client()
    _login(client)

    response = client.post(
        "/api/sessions",
        json={"name": "без CSRF"},
        headers={"Origin": EXPECTED_ORIGIN},
    )

    assert response.status_code == 403


def test_balance_requires_login() -> None:
    client = _client()

    response = client.get("/api/balance")

    assert response.status_code == 401


def test_balance_reads_credits_from_routerai(monkeypatch) -> None:
    import io
    import json

    import chat_bot.web_api as web_api

    client = _client()
    _login(client)
    monkeypatch.setattr(
        web_api,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(
            json.dumps({"data": {"credits": 12.345}}).encode()
        ),
    )

    response = client.get("/api/balance")

    assert response.status_code == 200
    assert response.json() == {"credits": 12.345}


def test_web_can_rename_active_session() -> None:
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf
    headers = {"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf}

    response = client.post(
        "/api/sessions/rename",
        json={"name": "Переименовано из веба"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Переименовано из веба"
    sessions = client.get("/api/sessions").json()["sessions"]
    assert sessions[0]["name"] == "Переименовано из веба"


def test_web_rename_requires_csrf() -> None:
    client = _client()
    _login(client)

    response = client.post(
        "/api/sessions/rename",
        json={"name": "Без CSRF"},
        headers={"Origin": EXPECTED_ORIGIN},
    )

    assert response.status_code == 403


def test_model_list_requires_login() -> None:
    client = _client()

    response = client.get("/api/models")

    assert response.status_code == 401


def test_model_list_includes_economic_compression_budgets() -> None:
    client = _client()
    _login(client)

    response = client.get("/api/models")

    assert response.status_code == 200
    budgets = {
        model["id"]: model["compression_budget"] for model in response.json()["models"]
    }
    assert budgets["anthropic/claude-haiku-5.5"] == 80_000
    assert budgets["openai/gpt-6-luna"] == 250_000


def test_web_can_select_model() -> None:
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf
    headers = {"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf}

    response = client.post(
        "/api/model",
        json={"model_id": "openai/gpt-6-luna"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["id"] == "openai/gpt-6-luna"
    assert client.get("/api/history").json()["model"] == "openai/gpt-6-luna"


def test_web_rejects_unknown_model() -> None:
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf

    response = client.post(
        "/api/model",
        json={"model_id": "unknown/model"},
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    assert response.status_code == 422


def test_web_uploads_utf8_text_file() -> None:
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf

    response = client.post(
        "/api/chat/upload",
        data={"message_text": "Изучи файл"},
        files=[("files", ("notes.md", "# Заголовок\nТекст".encode(), "text/markdown"))],
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    assert response.status_code == 200
    assert response.json()["text"] == "готово"


def test_web_upload_rejects_unsupported_file() -> None:
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf

    response = client.post(
        "/api/chat/upload",
        files=[
            ("files", ("payload.exe", b"not-supported", "application/octet-stream"))
        ],
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    assert response.status_code == 422


def test_web_upload_rejects_file_over_limit() -> None:
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf

    response = client.post(
        "/api/chat/upload",
        files=[("files", ("large.txt", b"x" * 32_000_001, "text/plain"))],
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    assert response.status_code == 413


def _office_bytes() -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
    return buffer.getvalue()


def test_web_upload_office_goes_through_files_api() -> None:
    llm = FakeLLM("готово")
    client = _client(llm=llm)
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf
    docx = _office_bytes()

    response = client.post(
        "/api/chat/upload",
        data={"message_text": "сделай резюме"},
        files=[
            (
                "files",
                ("report.docx", docx, "application/octet-stream"),
            )
        ],
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    assert response.status_code == 200
    assert llm.uploads == [("report.docx", docx, "application/zip")]
    assert llm.deleted == ["file-1"]


def test_web_upload_office_accepted_without_file_input() -> None:
    llm = FakeLLM("готово")
    client = _client(llm=llm, model="deepseek/deepseek-v4.1-flash-1017")
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf
    docx = _office_bytes()

    response = client.post(
        "/api/chat/upload",
        files=[("files", ("report.docx", docx, "application/octet-stream"))],
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    assert response.status_code == 200
    assert llm.uploads == [("report.docx", docx, "application/zip")]
    assert llm.deleted == ["file-1"]


def test_web_search_toggle_persists_for_supported_model() -> None:
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf

    response = client.post(
        "/api/web-search",
        json={"enabled": True},
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    assert response.status_code == 200
    assert response.json() == {"enabled": True}
    history = client.get("/api/history")
    assert history.status_code == 200
    assert history.json()["web_search"] is True


def test_web_search_toggle_rejected_for_unsupported_model() -> None:
    client = _client(model="deepseek/deepseek-v4-pro-0813")
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf

    response = client.post(
        "/api/web-search",
        json={"enabled": True},
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    assert response.status_code == 422
    history = client.get("/api/history")
    assert history.status_code == 200
    assert history.json()["web_search"] is False


def test_public_config_exposes_attachment_policy() -> None:
    client = _client()

    body = client.get("/api/config").json()

    assert body["bot_username"] == "thisis_chat_bot"
    assert body["limits"] == {
        "image_bytes": MAX_IMAGE_BYTES,
        "document_bytes": MAX_DOCUMENT_BYTES,
        "total_bytes": MAX_TOTAL_ATTACHMENT_BYTES,
        "files": MAX_FILES_PER_REQUEST,
        "inline_text_chars": MAX_INLINE_TEXT_CHARS,
    }
    assert MAX_IMAGE_BYTES == 20_000_000
    assert MAX_FILES_PER_REQUEST == 20
    accept = body["accept"].split(",")
    assert ".docx" in accept
    assert ".xlsx" in accept
    assert ".pptx" in accept
    assert "image/png" in accept


def test_markdown_export_requires_login() -> None:
    client = _client()

    response = client.get("/api/export")

    assert response.status_code == 401


def test_markdown_export_contains_active_session() -> None:
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf
    client.post(
        "/api/chat",
        json={"message": "экспортируемый вопрос"},
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    response = client.get("/api/export")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    assert "экспортируемый вопрос" in response.content.decode("utf-8-sig")
    assert "attachment;" in response.headers["content-disposition"]


def test_web_uploads_multiple_files_in_one_chat_turn(monkeypatch) -> None:
    from chat_bot.bot import BotApp

    calls = 0
    original = BotApp._chat

    async def counted_chat(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(BotApp, "_chat", counted_chat)
    client = _client()
    _login(client)
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf

    response = client.post(
        "/api/chat/upload",
        data={"message_text": "Сравни файлы"},
        files=[
            ("files", ("one.txt", b"first text", "text/plain")),
            ("files", ("two.md", b"# second", "text/markdown")),
        ],
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )

    assert response.status_code == 200
    assert response.json()["text"] == "готово"
    assert calls == 1


class RecordingFakeLLM(FakeLLM):
    def __init__(self, text: str = "готово") -> None:
        super().__init__(text)
        self.calls: list[dict[str, Any]] = []

    async def complete(self, **kwargs: Any) -> Completion:
        self.calls.append(kwargs)
        return Completion(text=self.text)


def _post_chat(client: TestClient, **payload: Any):
    csrf = client.cookies.get(CSRF_COOKIE)
    assert csrf
    return client.post(
        "/api/chat",
        json={"message": "привет", **payload},
        headers={"Origin": EXPECTED_ORIGIN, "X-CSRF-Token": csrf},
    )


def test_model_list_reasoning_levels_follow_probe() -> None:
    """Уровни в вебе берутся из реестра (проба 2026-12-18), без отдельного словаря."""
    client = _client()
    _login(client)

    models = {m["id"]: m for m in client.get("/api/models").json()["models"]}

    assert models["google/gemini-4-neon"]["reasoning_levels"] == []
    assert "max" in models["anthropic/claude-sonnet-5.5"]["reasoning_levels"]
    assert models["openai/gpt-6-luna"]["reasoning_levels"][0] == "none"
    assert "none" not in models["openai/gpt-6.2-sol"]["reasoning_levels"]


def test_chat_passes_selected_reasoning_level_for_graded_model() -> None:
    llm = RecordingFakeLLM()
    client = _client(llm=llm)
    _login(client)

    response = _post_chat(client, reasoning_effort="max")

    assert response.status_code == 200
    assert llm.calls[-1]["reasoning_effort"] == "max"


def test_chat_rejects_level_not_supported_by_graded_model() -> None:
    client = _client()
    _login(client)

    response = _post_chat(client, reasoning_effort="none")  # у Sonnet none нет

    assert response.status_code == 422


def test_chat_ignores_client_level_for_model_without_grading() -> None:
    """Gemini: селектор выключен, клиент шлёт значение по умолчанию — не 422."""
    llm = RecordingFakeLLM()
    client = _client(llm=llm, model="google/gemini-4-neon")
    _login(client)

    response = _post_chat(client, reasoning_effort="max")

    assert response.status_code == 200
    assert llm.calls[-1]["reasoning_effort"] != "max"
