"""Конфигурация бота из переменных окружения."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from chat_bot.models import MODEL_IDS, canonical_model_id

DEFAULT_BASE_URL = "https://routerai.ru/api/v1"
DEFAULT_MODEL = "anthropic/claude-sonnet-5.5"
DEFAULT_SUMMARY_MODEL = "anthropic/claude-haiku-5.5"

# Движки встроенного web search RouterAI. `native` тянет полные страницы в
# контекст: замер 2026-11-21 на haiku-5.5 дал 20 329 input-токенов (~0.26₽)
# против 818 у `exa` (~0.04₽) при одинаковом ответе — разница в 16 раз.
WEB_SEARCH_ENGINES: tuple[str, ...] = ("exa", "native")
DEFAULT_WEB_SEARCH_ENGINE = "exa"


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


def _parse_engine(raw: str) -> str:
    """Движок встроенного web search RouterAI."""
    value = raw.strip().lower() or "exa"
    if value not in WEB_SEARCH_ENGINES:
        raise ValueError(
            f"WEB_SEARCH_ENGINE={raw!r} неизвестен, допустимо: {WEB_SEARCH_ENGINES}"
        )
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
    summary_model: str = DEFAULT_SUMMARY_MODEL
    # Значения по умолчанию для новой сессии (пользователь меняет их в /settings).
    default_max_tokens: int = 4096
    default_compression_on: bool = True
    default_keep_recent: int = 6
    # Встроенный web search RouterAI: `plugins=[{"id": "web", ...}]` в
    # extra_body. Передаётся только для моделей с caps.web_search (у DeepSeek
    # его нет вовсе) и только когда пользователь включил тумблер.
    web_search_engine: str = DEFAULT_WEB_SEARCH_ENGINE
    web_search_max_results: int = 5
    # Жёсткий потолок истории (сообщений). Должен быть заметно выше порога
    # сжатия, иначе trim() обрезает раньше, чем триггер сработает: при 40
    # сообщениях эвристика даёт ~23K токенов, а триггер требует 80K —
    # сжатие не наступало никогда. 200 сообщений ≈ 350K символов ≈ 80-110K
    # реальных токенов, то есть порог достижим с запасом.
    max_history: int = 200
    # Файл SQLite с сессиями. Пусто — история живёт только в памяти процесса.
    session_db: str = ""
    # Пустой набор = доступ открыт всем пользователям.
    allowed_user_ids: frozenset[int] = field(default_factory=frozenset)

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

        max_tokens = _parse_int(source.get("MAX_TOKENS", "4096"), "MAX_TOKENS")
        if max_tokens < 1:
            raise ValueError("MAX_TOKENS должен быть >= 1")

        keep_recent = _parse_int(source.get("KEEP_RECENT", "6"), "KEEP_RECENT")
        if keep_recent < 1:
            raise ValueError("KEEP_RECENT должен быть >= 1")

        max_history = _parse_int(source.get("MAX_HISTORY", "200"), "MAX_HISTORY")
        if max_history < 1:
            raise ValueError("MAX_HISTORY должен быть >= 1")

        compression = source.get("COMPRESSION_ON", "1").strip().lower()

        return cls(
            bot_token=bot_token,
            routerai_api_key=api_key,
            routerai_base_url=source.get("ROUTERAI_BASE_URL", DEFAULT_BASE_URL).strip(),
            models_cache_ttl=_parse_positive_int(
                source.get("MODELS_CACHE_TTL", "24"), "MODELS_CACHE_TTL"
            ),
            models_cache_dir=source.get("MODELS_CACHE_DIR", "").strip(),
            default_model=_parse_model(source, "DEFAULT_MODEL", DEFAULT_MODEL),
            summary_model=_parse_model(source, "SUMMARY_MODEL", DEFAULT_SUMMARY_MODEL),
            default_max_tokens=max_tokens,
            default_compression_on=compression not in ("0", "false", "no", "off"),
            default_keep_recent=keep_recent,
            web_search_engine=_parse_engine(source.get("WEB_SEARCH_ENGINE", "")),
            web_search_max_results=_parse_positive_int(
                source.get("WEB_SEARCH_MAX_RESULTS", "5"), "WEB_SEARCH_MAX_RESULTS"
            ),
            max_history=max_history,
            session_db=source.get("SESSION_DB", "").strip(),
            allowed_user_ids=_parse_user_ids(source.get("ALLOWED_USER_IDS", "")),
        )
