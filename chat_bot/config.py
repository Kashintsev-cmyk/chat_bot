"""Конфигурация бота из переменных окружения."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from chat_bot.models import MODEL_IDS, canonical_model_id, get_model

DEFAULT_BASE_URL = "https://routerai.ru/api/v1"
DEFAULT_MODEL = "anthropic/claude-sonnet-5.5"


def web_search_engine_for_model(model_id: str) -> str | None:
    """Подобрать движок поиска по семейству модели.

    GPT использует native, Claude — Exa. Модели без web search возвращают None.
    """
    model = get_model(model_id)
    if model is None or not model.capabilities.web_search:
        return None
    if model.id.startswith("openai/"):
        return "native"
    if model.id.startswith("anthropic/"):
        return "exa"
    return None


def _parse_int(raw: str, name: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name}={raw!r} должен быть целым числом") from exc


def _parse_user_ids(raw: str) -> frozenset[int]:
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part:
            ids.add(_parse_int(part, "ALLOWED_USER_IDS"))
    return frozenset(ids)


def _parse_bool(raw: str, name: str) -> bool:
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off", ""):
        return False
    raise ValueError(f"{name} должно быть true/false, 1/0, yes/no или on/off")


def _parse_positive_int(raw: str, name: str) -> int:
    value = _parse_int(raw, name)
    if value < 1:
        raise ValueError(f"{name}={value} должен быть >= 1")
    return value


def _parse_model(source: Mapping[str, str], name: str, default: str) -> str:
    value = canonical_model_id(source.get(name, default).strip())
    if value not in MODEL_IDS:
        raise ValueError(f"{name}={value!r} нет в каталоге: {MODEL_IDS}")
    return value


@dataclass(frozen=True)
class Settings:
    bot_token: str
    routerai_api_key: str
    routerai_base_url: str = DEFAULT_BASE_URL
    # TTL дискового кэша каталога моделей, часы (как в agent-coder).
    models_cache_ttl: int = 24
    # Каталог дискового кэша каталога моделей. Пусто — XDG-дефолт
    # ($XDG_CACHE_HOME/chat_bot или ~/.cache/chat_bot). В systemd-юните
    # задаётся явно: ProtectHome=read-only делает ~/.cache недоступным на запись.
    models_cache_dir: str = ""
    default_model: str = DEFAULT_MODEL
    # Общий операторский предел ответа для всех клиентов.
    # 0 — максимум выбранной модели; положительное значение — общий потолок.
    default_max_tokens: int = 0
    default_compression_on: bool = True
    # Встроенный web search RouterAI: `plugins=[{"id": "web", ...}]` в
    # extra_body. Передаётся только для моделей с caps.web_search (у DeepSeek
    # его нет вовсе) и только когда пользователь включил тумблер.
    web_search_max_results: int = 5
    # Опциональный жёсткий потолок истории в сообщениях; 0 отключает его.
    # По умолчанию историю ограничивает компрессия по токеновому бюджету модели.
    max_history: int = 0
    # Чтение файлов ядром выключено по умолчанию и разрешается одному Telegram ID.
    debug_file_access: bool = False
    debug_file_root: str = ""
    debug_file_user_id: int | None = None
    # Файл SQLite с сессиями. Пусто — история живёт только в памяти процесса.
    session_db: str = ""
    # Пустой набор = доступ открыт всем пользователям.
    allowed_user_ids: frozenset[int] = field(default_factory=frozenset)
    web_bot_username: str = ""
    web_session_secret: str = ""

    @property
    def web_enabled(self) -> bool:
        """Веб-вход доступен только при настроенном боте и allowlist."""
        return bool(
            self.web_bot_username and self.web_session_secret and self.allowed_user_ids
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env

        bot_token = source.get("BOT_TOKEN", "").strip()
        api_key = source.get("ROUTERAI_API_KEY", "").strip()
        missing = [
            name
            for name, value in (
                ("BOT_TOKEN", bot_token),
                ("ROUTERAI_API_KEY", api_key),
            )
            if not value
        ]
        if missing:
            raise ValueError("Не заданы переменные окружения: " + ", ".join(missing))

        max_tokens = _parse_int(source.get("MAX_TOKENS", "0"), "MAX_TOKENS")
        if max_tokens < 0:
            raise ValueError("MAX_TOKENS должен быть >= 0 (0 = максимум модели)")

        max_history = _parse_int(source.get("MAX_HISTORY", "0"), "MAX_HISTORY")
        if max_history < 0:
            raise ValueError("MAX_HISTORY должен быть >= 0")

        compression = source.get("COMPRESSION_ON", "1").strip().lower()
        debug_file_access = _parse_bool(
            source.get("DEBUG_FILE_ACCESS", "0"), "DEBUG_FILE_ACCESS"
        )
        debug_file_root = source.get("DEBUG_FILE_ROOT", "").strip()
        if debug_file_access:
            root_path = Path(debug_file_root)
            if not debug_file_root:
                raise ValueError("DEBUG_FILE_ROOT обязателен при DEBUG_FILE_ACCESS=1")
            if not root_path.is_absolute() or ".." in root_path.parts:
                raise ValueError(
                    "DEBUG_FILE_ROOT должен быть абсолютным путём без '..'"
                )
        raw_debug_user_id = source.get("DEBUG_FILE_USER_ID", "").strip()
        debug_file_user_id = (
            _parse_positive_int(raw_debug_user_id, "DEBUG_FILE_USER_ID")
            if raw_debug_user_id
            else None
        )
        if debug_file_access and debug_file_user_id is None:
            raise ValueError("DEBUG_FILE_USER_ID обязателен при DEBUG_FILE_ACCESS=1")

        return cls(
            bot_token=bot_token,
            routerai_api_key=api_key,
            routerai_base_url=source.get("ROUTERAI_BASE_URL", DEFAULT_BASE_URL).strip(),
            models_cache_ttl=_parse_positive_int(
                source.get("MODELS_CACHE_TTL", "24"), "MODELS_CACHE_TTL"
            ),
            models_cache_dir=source.get("MODELS_CACHE_DIR", "").strip(),
            default_model=_parse_model(source, "DEFAULT_MODEL", DEFAULT_MODEL),
            default_max_tokens=max_tokens,
            default_compression_on=compression not in ("0", "false", "no", "off"),
            web_search_max_results=_parse_positive_int(
                source.get("WEB_SEARCH_MAX_RESULTS", "5"), "WEB_SEARCH_MAX_RESULTS"
            ),
            max_history=max_history,
            session_db=source.get("SESSION_DB", "").strip(),
            debug_file_access=debug_file_access,
            debug_file_root=debug_file_root,
            debug_file_user_id=debug_file_user_id,
            allowed_user_ids=_parse_user_ids(source.get("ALLOWED_USER_IDS", "")),
            web_bot_username=source.get("WEB_BOT_USERNAME", "").strip().lstrip("@"),
            web_session_secret=source.get("WEB_SESSION_SECRET", "").strip(),
        )
