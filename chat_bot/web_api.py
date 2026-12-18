"""Авторизация и чат API для адаптивного веб-клиента."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import quote
from urllib.request import Request as URLRequest
from urllib.request import urlopen

from fastapi import (
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field

from chat_bot.attachment_policy import (
    MAX_FILES_PER_REQUEST,
    MAX_IMAGE_BYTES,
    MAX_TOTAL_ATTACHMENT_BYTES,
    megabytes,
)
from chat_bot.attachment_policy import public_config as public_config_policy
from chat_bot.documents import (
    DocumentError,
    PreparedDocument,
    format_text_document,
    prepare_document,
)
from chat_bot.export import render_session_markdown, session_filename
from chat_bot.images import sniff_mime
from chat_bot.models import REASONING_EFFORT_LEVELS_BY_MODEL, get_model
from chat_bot.pricing import compression_budget
from chat_bot.state import DELETE_LAST, DELETE_NOT_FOUND
from chat_bot.tasks import spawn
from chat_bot.temporary_files import uploaded_file_parts
from chat_bot.web_auth import verify_telegram_login

if TYPE_CHECKING:
    from chat_bot.bot import BotApp
    from chat_bot.config import Settings

SESSION_COOKIE = "chat_web_session"
CSRF_COOKIE = "chat_web_csrf"
SESSION_MAX_AGE = 7 * 24 * 60 * 60
EXPECTED_ORIGIN = "https://chat.free-example.online"
WEB_UNSUPPORTED_TEXT = (
    "Поддерживаются изображения, PDF, Office (DOCX, XLSX, PPTX), TXT и MD."
)
logger = logging.getLogger(__name__)


class TelegramLogin(BaseModel):
    data: dict[str, Any]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20_000)
    reasoning_effort: str = Field(default="low", max_length=10)


class SessionCreateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=40)


class SessionSelectRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=32)


class SessionRenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    session_id: str | None = Field(default=None, min_length=1, max_length=32)


class SessionDeleteRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=32)


class ModelSelectRequest(BaseModel):
    model_id: str = Field(min_length=1, max_length=100)


class WebSearchRequest(BaseModel):
    enabled: bool


class _WebUser:
    def __init__(self, user_id: int) -> None:
        self.id = user_id


class _WebChat:
    def __init__(self, chat_id: int) -> None:
        self.id = chat_id


class _WebMessage:
    """Минимальный адаптер для общей логики BotApp._chat."""

    def __init__(self, user_id: int) -> None:
        self.from_user = _WebUser(user_id)
        self.chat = _WebChat(user_id)
        self.answers: list[str] = []

    async def answer(self, text: str, **kwargs: Any) -> _WebMessage:
        self.answers.append(text)
        return self


def create_web_app(settings: Settings, bot_app: BotApp) -> FastAPI:
    if not settings.web_enabled:
        raise ValueError("Веб-доступ требует username, секрет и allowlist")

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    web_dir = Path(__file__).with_name("web")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(
            web_dir / "index.html",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/style.css", include_in_schema=False)
    async def stylesheet() -> FileResponse:
        return FileResponse(
            web_dir / "style.css",
            media_type="text/css",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/app.js", include_in_schema=False)
    async def javascript() -> FileResponse:
        return FileResponse(
            web_dir / "app.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/vendor/{asset_name}", include_in_schema=False)
    async def vendor_asset(asset_name: str) -> FileResponse:
        vendor_assets = {
            "prism.min.js": ("prism.min.js", "application/javascript"),
            "prism-vsc-dark-plus.min.css": (
                "prism-vsc-dark-plus.min.css",
                "text/css",
            ),
        }
        asset = vendor_assets.get(asset_name)
        if asset is None:
            raise HTTPException(status_code=404, detail="Файл не найден")
        filename, media_type = asset
        return FileResponse(
            web_dir / "vendor" / filename,
            media_type=media_type,
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.webmanifest", include_in_schema=False)
    async def web_manifest() -> FileResponse:
        return FileResponse(
            web_dir / "manifest.webmanifest",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/icons/{icon_name}", include_in_schema=False)
    async def web_icon(icon_name: str) -> FileResponse:
        icon_files = {
            "brand-star.svg": ("brand-star.svg", "image/svg+xml"),
            "icon-192.png": ("icon-192.png", "image/png"),
            "icon-512.png": ("icon-512.png", "image/png"),
            "icon-maskable-512.png": ("icon-maskable-512.png", "image/png"),
            "apple-touch-icon-180.png": ("apple-touch-icon-180.png", "image/png"),
        }
        icon = icon_files.get(icon_name)
        if icon is None:
            raise HTTPException(status_code=404, detail="Иконка не найдена")
        filename, media_type = icon
        return FileResponse(web_dir / "icons" / filename, media_type=media_type)

    serializer = URLSafeTimedSerializer(
        settings.web_session_secret,
        salt="chat-bot-web-session-v1",
    )

    def check_origin(request: Request) -> None:
        if request.headers.get("origin") != EXPECTED_ORIGIN:
            raise HTTPException(status_code=403, detail="Недопустимый источник запроса")

    def authenticated_user(request: Request) -> int:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            raise HTTPException(status_code=401, detail="Требуется вход через Telegram")
        try:
            payload = serializer.loads(token, max_age=SESSION_MAX_AGE)
        except (BadSignature, SignatureExpired):
            raise HTTPException(status_code=401, detail="Сессия истекла") from None

        user_id = payload.get("uid") if isinstance(payload, dict) else None
        if (
            not isinstance(user_id, int)
            or isinstance(user_id, bool)
            or user_id not in settings.allowed_user_ids
        ):
            raise HTTPException(status_code=403, detail="Доступ закрыт")
        return user_id

    def check_csrf(request: Request) -> None:
        cookie_token = request.cookies.get(CSRF_COOKIE, "")
        header_token = request.headers.get("x-csrf-token", "")
        if (
            not cookie_token
            or not header_token
            or not hmac.compare_digest(cookie_token, header_token)
        ):
            raise HTTPException(status_code=403, detail="Проверка CSRF не пройдена")

    balance_cache: dict[str, float] = {"value": 0.0, "expires": 0.0}

    def fetch_balance() -> float:
        request = URLRequest(
            "https://routerai.ru/api/v1/credits",
            headers={
                "Authorization": f"Bearer {settings.routerai_api_key}",
                "Accept": "application/json",
            },
        )
        with urlopen(request, timeout=10) as response:  # nosec B310
            payload = json.load(response)
        value = payload.get("data", {}).get("credits")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("RouterAI returned an invalid balance")
        return float(value)

    @app.get("/api/balance")
    async def balance(request: Request) -> dict[str, float]:
        authenticated_user(request)
        now = time.monotonic()
        if now >= balance_cache["expires"]:
            try:
                value = await asyncio.to_thread(fetch_balance)
            except Exception:
                raise HTTPException(
                    status_code=502,
                    detail="Не удалось получить баланс RouterAI",
                ) from None
            balance_cache["value"] = value
            balance_cache["expires"] = time.monotonic() + 60
        return {"credits": balance_cache["value"]}

    @app.get("/api/models")
    async def list_models(request: Request) -> dict[str, Any]:
        authenticated_user(request)
        from chat_bot.models import MODEL_IDS

        models = []
        for model_id in MODEL_IDS:
            model = get_model(model_id)
            if model is not None:
                models.append(
                    {
                        "id": model.id,
                        "title": model.title,
                        "tier": model.tier,
                        "compression_budget": compression_budget(model.id),
                        "vision": model.capabilities.vision,
                        "web_search": model.capabilities.web_search,
                        "reasoning_levels": list(
                            REASONING_EFFORT_LEVELS_BY_MODEL.get(model.id, ())
                        ),
                    }
                )
        return {"models": models}

    @app.post("/api/model")
    async def select_model(
        payload: ModelSelectRequest, request: Request
    ) -> dict[str, str]:
        user_id = authenticated_user(request)
        check_origin(request)
        check_csrf(request)
        model = get_model(payload.model_id)
        if model is None:
            raise HTTPException(status_code=422, detail="Неизвестная модель")
        await bot_app.store.ensure_loaded(user_id)
        session = bot_app.store.get(user_id)
        async with session.lock:
            session.settings.model = model.id
            session.settings.clamp_to_model(model)
            await bot_app.store.save(user_id, session)
        return {"id": model.id, "title": model.title}

    @app.post("/api/web-search")
    async def set_web_search(
        payload: WebSearchRequest, request: Request
    ) -> dict[str, bool]:
        user_id = authenticated_user(request)
        check_origin(request)
        check_csrf(request)
        await bot_app.store.ensure_loaded(user_id)
        session = bot_app.store.get(user_id)
        async with session.lock:
            model = get_model(session.settings.model)
            if model is None or not model.capabilities.web_search:
                raise HTTPException(
                    status_code=422,
                    detail="Текущая модель не поддерживает поиск в интернете.",
                )
            session.settings.web_search = payload.enabled
            await bot_app.store.save(user_id, session)
        return {"enabled": session.settings.web_search}

    @app.get("/api/config")
    async def public_config() -> dict[str, Any]:
        return {"bot_username": settings.web_bot_username, **public_config_policy()}

    @app.get("/api/history")
    async def history(
        request: Request, session_id: str | None = None
    ) -> dict[str, Any]:
        user_id = authenticated_user(request)
        await bot_app.store.ensure_loaded(user_id)
        if session_id:
            session = None
            session_name = None
            for item in bot_app.store.list_sessions(user_id):
                if item.id == session_id:
                    session = item.session
                    session_name = item.name
                    break
            if session is None:
                raise HTTPException(status_code=404, detail="Сессия не найдена")
        else:
            session = bot_app.store.get(user_id)
            session_name = bot_app.store.active_name(user_id)
        async with session.lock:
            return {
                "session_name": session_name,
                "model": session.settings.model,
                "web_search": session.settings.web_search,
                "summary": session.compression.summary,
                "total_input_tokens": session.total_input_tokens,
                "total_output_tokens": session.total_output_tokens,
                "total_reasoning_tokens": session.total_reasoning_tokens,
                "total_cache_read_tokens": session.total_cache_read_tokens,
                "total_cost_rub": session.total_cost_rub,
                "last_context_tokens": session.last_input_tokens,
                "context_budget": compression_budget(session.settings.model),
                "messages": [
                    {
                        "role": message.role,
                        "content": message.content,
                        "created_at": message.created_at,
                    }
                    for message in session.history
                ],
            }

    @app.get("/api/sessions")
    async def list_sessions(request: Request) -> dict[str, Any]:
        user_id = authenticated_user(request)
        await bot_app.store.ensure_loaded(user_id)
        active_id = bot_app.store.active_id(user_id)
        return {
            "active_id": active_id,
            "sessions": [
                {
                    "id": item.id,
                    "name": item.name,
                    "active": item.id == active_id,
                    "message_count": len(item.session.history),
                    "model": item.session.settings.model,
                }
                for item in bot_app.store.list_sessions(user_id)
            ],
        }

    @app.post("/api/sessions")
    async def create_session(
        payload: SessionCreateRequest, request: Request
    ) -> dict[str, str]:
        user_id = authenticated_user(request)
        check_origin(request)
        check_csrf(request)
        await bot_app.store.ensure_loaded(user_id)
        sessions = bot_app.store.list_sessions(user_id)
        empty_session = next(
            (item for item in reversed(sessions) if not item.session.history),
            None,
        )
        if empty_session is not None and len(sessions) > 1:
            session = bot_app.store.select(user_id, empty_session.id)
            assert session is not None
        else:
            session = bot_app.store.create(user_id, payload.name)
        await bot_app.store.save(user_id, session)
        return {
            "id": bot_app.store.active_id(user_id),
            "name": bot_app.store.active_name(user_id),
        }

    @app.post("/api/sessions/select")
    async def select_session(
        payload: SessionSelectRequest, request: Request
    ) -> dict[str, str]:
        user_id = authenticated_user(request)
        check_origin(request)
        check_csrf(request)
        await bot_app.store.ensure_loaded(user_id)
        session = bot_app.store.select(user_id, payload.session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Сессия не найдена")

        async def _persist_active() -> None:
            try:
                await bot_app.store.save(user_id, session)
            except Exception:
                logger.exception(
                    "не удалось сохранить активную сессию чата %s", user_id
                )

        spawn(_persist_active(), name="persist-active-session")
        return {
            "id": bot_app.store.active_id(user_id),
            "name": bot_app.store.active_name(user_id),
        }

    @app.post("/api/sessions/rename")
    async def rename_session(
        payload: SessionRenameRequest, request: Request
    ) -> dict[str, str]:
        user_id = authenticated_user(request)
        check_origin(request)
        check_csrf(request)
        await bot_app.store.ensure_loaded(user_id)
        name = payload.name.strip()
        renamed = (
            bot_app.store.rename(user_id, payload.session_id, name)
            if payload.session_id
            else bot_app.store.rename_active(user_id, name)
        )
        if not name or not renamed:
            raise HTTPException(
                status_code=422,
                detail="Введите непустое имя сессии или проверьте выбранную сессию",
            )
        await bot_app.store.save(user_id, bot_app.store.get(user_id))
        return {
            "id": payload.session_id or bot_app.store.active_id(user_id),
            "name": name[:40],
        }

    @app.post("/api/sessions/delete")
    async def delete_session(
        payload: SessionDeleteRequest, request: Request
    ) -> dict[str, str]:
        user_id = authenticated_user(request)
        check_origin(request)
        check_csrf(request)
        await bot_app.store.ensure_loaded(user_id)
        result = bot_app.store.delete(user_id, payload.session_id)
        if result == DELETE_LAST:
            raise HTTPException(
                status_code=409,
                detail="Нельзя удалить последнюю сессию — сначала создайте новую.",
            )
        if result == DELETE_NOT_FOUND:
            raise HTTPException(status_code=404, detail="Сессия не найдена")
        await bot_app.store.save(user_id, bot_app.store.get(user_id))
        return {"status": "ok", "active_id": bot_app.store.active_id(user_id)}

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/auth/telegram")
    async def telegram_login(payload: TelegramLogin, request: Request) -> Response:
        check_origin(request)
        user_id = verify_telegram_login(payload.data, settings.bot_token)
        if user_id is None or user_id not in settings.allowed_user_ids:
            raise HTTPException(status_code=403, detail="Доступ закрыт")

        csrf_token = secrets.token_urlsafe(32)
        response = Response(
            content='{"ok":true}',
            media_type="application/json",
        )
        response.set_cookie(
            SESSION_COOKIE,
            serializer.dumps({"uid": user_id}),
            max_age=SESSION_MAX_AGE,
            httponly=True,
            secure=True,
            samesite="lax",
            path="/",
        )
        response.set_cookie(
            CSRF_COOKIE,
            csrf_token,
            max_age=SESSION_MAX_AGE,
            httponly=False,
            secure=True,
            samesite="lax",
            path="/",
        )
        return response

    @app.get("/api/me")
    async def me(request: Request) -> dict[str, int]:
        return {"user_id": authenticated_user(request)}

    @app.post("/api/chat")
    async def chat(payload: ChatRequest, request: Request) -> dict[str, Any]:
        user_id = authenticated_user(request)
        check_origin(request)
        check_csrf(request)

        await bot_app.store.ensure_loaded(user_id)
        session = bot_app.store.get(user_id)
        levels = REASONING_EFFORT_LEVELS_BY_MODEL.get(session.settings.model, ())
        if payload.reasoning_effort not in levels:
            raise HTTPException(
                status_code=422, detail="Уровень reasoning недоступен для этой модели."
            )
        message = _WebMessage(user_id)
        completion = await bot_app._chat(
            message,  # type: ignore[arg-type]
            session,
            payload.message,
            history_before=len(session.history),
            return_completion=True,
            reasoning_effort=payload.reasoning_effort,
            reasoning_effort_override=True,
        )
        if completion is None:
            detail = (
                message.answers[-1]
                if message.answers
                else ("Не удалось получить ответ от модели.")
            )
            raise HTTPException(status_code=502, detail=detail)

        balance_cache["expires"] = 0.0
        return {
            "text": completion.text,
            "reasoning": completion.reasoning
            if session.settings.show_reasoning
            else "",
            "sources": completion.sources,
            "model": session.settings.model,
            "input_tokens": completion.input_tokens,
            "output_tokens": completion.output_tokens,
            "cost": completion.cost,
        }

    @app.post("/api/chat/upload")
    async def chat_upload(
        request: Request,
        files: Annotated[list[UploadFile], File()],
        message_text: Annotated[str, Form(max_length=20_000)] = "",
        reasoning_effort: Annotated[str, Form(max_length=10)] = "low",
    ) -> dict[str, Any]:
        user_id = authenticated_user(request)
        check_origin(request)
        check_csrf(request)

        if not files or len(files) > MAX_FILES_PER_REQUEST:
            raise HTTPException(
                status_code=422,
                detail=f"Выберите от 1 до {MAX_FILES_PER_REQUEST} файлов.",
            )

        await bot_app.store.ensure_loaded(user_id)
        session = bot_app.store.get(user_id)
        model = get_model(session.settings.model)
        levels = REASONING_EFFORT_LEVELS_BY_MODEL.get(session.settings.model, ())
        if reasoning_effort not in levels:
            raise HTTPException(
                status_code=422, detail="Уровень reasoning недоступен для этой модели."
            )

        uploaded_documents: list[PreparedDocument] = []
        text_parts: list[str] = []
        total_bytes = 0

        for upload in files:
            filename = upload.filename or "upload"
            data = await upload.read(MAX_TOTAL_ATTACHMENT_BYTES + 1 - total_bytes)
            total_bytes += len(data)
            if total_bytes > MAX_TOTAL_ATTACHMENT_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        "Общий размер файлов превышает "
                        f"{megabytes(MAX_TOTAL_ATTACHMENT_BYTES)}."
                    ),
                )
            if not data:
                raise HTTPException(
                    status_code=422,
                    detail=f"Файл «{filename}» пустой.",
                )

            image_mime = sniff_mime(data)
            if image_mime is not None:
                if len(data) > MAX_IMAGE_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"Изображение «{filename}» больше "
                            f"{megabytes(MAX_IMAGE_BYTES)}."
                        ),
                    )
                if model is None or not model.capabilities.vision:
                    raise HTTPException(
                        status_code=422,
                        detail="Текущая модель не поддерживает изображения.",
                    )
                uploaded_documents.append(
                    PreparedDocument(filename, data, mime_type=image_mime)
                )
                text_parts.append(f"Изображение: {filename}")
                continue

            try:
                document = prepare_document(filename, data)
            except DocumentError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None

            if document.is_office:
                uploaded_documents.append(document)
                text_parts.append(f"Документ Office: {document.filename}")
            elif document.text is not None:
                text_parts.append(
                    format_text_document(document.filename, document.text)
                )
            elif document.is_pdf:
                uploaded_documents.append(document)
                text_parts.append(f"PDF-документ: {document.filename}")
            else:
                raise HTTPException(
                    status_code=422,
                    detail=WEB_UNSUPPORTED_TEXT,
                )

        prompt = message_text.strip()
        attachment_notes = "\n".join(text_parts)
        if prompt and attachment_notes:
            prompt = f"{prompt}\n\n{attachment_notes}"
        elif attachment_notes:
            prompt = f"Проанализируй приложенные материалы.\n\n{attachment_notes}"
        else:
            prompt = prompt or "Проанализируй приложенные изображения."

        uploaded_files = [
            (document.filename, document.data, document.mime_type)
            for document in uploaded_documents
        ]
        try:
            async with uploaded_file_parts(bot_app.llm, uploaded_files) as file_parts:
                completion = await bot_app._chat(
                    _WebMessage(user_id),  # type: ignore[arg-type]
                    session,
                    prompt,
                    file_parts=file_parts or None,
                    history_before=len(session.history),
                    return_completion=True,
                    reasoning_effort=reasoning_effort,
                    reasoning_effort_override=True,
                )
        except Exception as exc:
            if isinstance(exc, HTTPException):
                raise
            logger.exception("не удалось передать вложения в RouterAI")
            raise HTTPException(
                status_code=502,
                detail="Не удалось передать файлы в RouterAI. Попробуйте позже.",
            ) from None
        finally:
            if uploaded_documents:
                async with session.lock:
                    for history_message in session.history:
                        if history_message.file_parts:
                            history_message.file_parts = []
                            history_message.content += "\n[вложения были приложены только к предыдущему запросу]"
                            await bot_app.store.save(user_id, session)
                            break

        if completion is None:
            raise HTTPException(
                status_code=502,
                detail="Не удалось получить ответ от модели.",
            )

        balance_cache["expires"] = 0.0
        return {
            "text": completion.text,
            "reasoning": completion.reasoning
            if session.settings.show_reasoning
            else "",
            "sources": completion.sources,
            "model": session.settings.model,
        }

    @app.get("/api/export")
    async def export_markdown(request: Request) -> Response:
        user_id = authenticated_user(request)
        await bot_app.store.ensure_loaded(user_id)
        session = bot_app.store.get(user_id)
        async with session.lock:
            active_id = bot_app.store.active_id(user_id)
            item = next(
                entry
                for entry in bot_app.store.list_sessions(user_id)
                if entry.id == active_id
            )
            now = datetime.now(UTC)
            body = render_session_markdown(item, active=True, exported_at=now)
            filename = quote(session_filename(item, now))
        return Response(
            content=body.encode("utf-8-sig"),
            media_type="text/markdown",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
        )

    @app.get("/api/sessions/{session_id}/export")
    async def export_named_session(session_id: str, request: Request) -> Response:
        user_id = authenticated_user(request)
        await bot_app.store.ensure_loaded(user_id)
        item = next(
            (
                entry
                for entry in bot_app.store.list_sessions(user_id)
                if entry.id == session_id
            ),
            None,
        )
        if item is None:
            raise HTTPException(status_code=404, detail="Сессия не найдена")
        async with item.session.lock:
            now = datetime.now(UTC)
            body = render_session_markdown(
                item,
                active=item.id == bot_app.store.active_id(user_id),
                exported_at=now,
            )
            filename = quote(session_filename(item, now))
        return Response(
            content=body.encode("utf-8-sig"),
            media_type="text/markdown",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
        )

    @app.post("/api/logout")
    async def logout(request: Request) -> Response:
        authenticated_user(request)
        check_origin(request)
        check_csrf(request)
        response = Response(content='{"ok":true}', media_type="application/json")
        response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True)
        response.delete_cookie(CSRF_COOKIE, path="/", secure=True)
        return response

    return app
