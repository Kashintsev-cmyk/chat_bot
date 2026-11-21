"""Каталог моделей RouterAI: API + дисковый кэш + fallback.

Структура скопирована из agent_coder/model_catalog.py (2026-11-17).
Единый источник: models.MODELS — статический fallback.
При старте: catalog.init() → load_from_cache → refresh (non-blocking).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI

from chat_bot.config import Settings
from chat_bot.models import (
    DEFAULT_CONTEXT_BUDGET,
    MODELS,
    ModelCapabilities,
    ModelInfo,
)

logger = logging.getLogger(__name__)

_CACHE_VERSION = 1
# Пороги tier по pricing.prompt (₽ за 1M токенов).
_TIER_FAST_MAX = 15.0
_TIER_BALANCED_MAX = 200.0


def _default_cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")
    return Path(base) / "chat_bot"


def _resolve_cache_dir(configured: str) -> Path:
    """Каталог кэша: MODELS_CACHE_DIR, иначе XDG-дефолт.

    В systemd-юните `ProtectHome=read-only` делает `~/.cache` недоступным на
    запись, поэтому в проде путь задаётся явно (CacheDirectory=chat-bot).
    """
    if configured:
        return Path(configured).expanduser()
    return _default_cache_dir()


def _tier_for_price(prompt_price_per_million: float) -> str:
    if prompt_price_per_million <= _TIER_FAST_MAX:
        return "fast"
    if prompt_price_per_million <= _TIER_BALANCED_MAX:
        return "balanced"
    return "premium"


def _modelinfo_from_dict(data: dict[str, Any]) -> ModelInfo:
    caps_raw = data.get("capabilities") or {}
    caps = ModelCapabilities(
        reasoning_levels=tuple(caps_raw.get("reasoning_levels") or ()),
        vision=bool(caps_raw.get("vision", False)),
        file_input=bool(caps_raw.get("file_input", False)),
        tools=bool(caps_raw.get("tools", False)),
        web_search=bool(caps_raw.get("web_search", False)),
        context_window=int(caps_raw.get("context_window", 0)),
        long_context_threshold=int(caps_raw.get("long_context_threshold", 100_000)),
        context_budget=int(caps_raw.get("context_budget", DEFAULT_CONTEXT_BUDGET)),
    )
    return ModelInfo(
        id=data["id"],
        title=data["title"],
        description=data.get("description", ""),
        tier=data.get("tier", "balanced"),
        capabilities=caps,
    )


class ModelCatalog:
    def __init__(self) -> None:
        self._models: dict[str, ModelInfo] = dict(MODELS)
        self._source = "fallback"
        self._cache_ttl_hours = 24
        self._cache_dir = _default_cache_dir()

    def init(self, settings: Settings) -> None:
        self._cache_ttl_hours = max(1, settings.models_cache_ttl)
        self._cache_dir = _resolve_cache_dir(settings.models_cache_dir)
        self.load_from_fallback()
        self.load_from_cache()

    @property
    def cache_path(self) -> Path:
        return self._cache_dir / "models.json"

    @property
    def source(self) -> str:
        return self._source

    def all(self) -> list[ModelInfo]:
        return list(self._models.values())

    def get(self, model_id: str) -> ModelInfo | None:
        return self._models.get(model_id)

    def default(self) -> ModelInfo:
        if self._models:
            return next(iter(self._models.values()))
        return MODELS[MODEL_IDS_FALLBACK[0]]

    def load_from_fallback(self) -> None:
        self._models = dict(MODELS)
        self._source = "fallback"

    def load_from_cache(self) -> bool:
        path = self.cache_path
        try:
            raw = path.read_text(encoding="utf-8")
        except (FileNotFoundError, OSError):
            return False
        try:
            payload = json.loads(raw)
        except (ValueError, TypeError):
            return False
        version = payload.get("_version")
        if version != _CACHE_VERSION:
            logger.info(
                "model cache version mismatch: %s != %d", version, _CACHE_VERSION
            )
            return False
        loaded_at = payload.get("_loaded_at", 0)
        if not isinstance(loaded_at, (int, float)) or isinstance(loaded_at, bool):
            logger.warning("model cache without _loaded_at — игнорирую")
            return False
        if time.time() - loaded_at > self._cache_ttl_hours * 3600:
            logger.info("model cache stale (>%dh)", self._cache_ttl_hours)
            return False
        raw_models = payload.get("models")
        if not isinstance(raw_models, dict):
            logger.warning("model cache без словаря models — игнорирую")
            return False
        try:
            parsed = {
                mid: _modelinfo_from_dict(data)
                for mid, data in raw_models.items()
                if isinstance(data, dict)
            }
        except (TypeError, ValueError) as exc:
            logger.warning("model cache unreadable: %s", exc)
            return False
        if not parsed:
            return False
        self._models = parsed
        self._source = "cache"
        logger.info("model catalog from cache: %d", len(parsed))
        return True

    def _write_cache(self) -> None:
        payload = {
            "_version": _CACHE_VERSION,
            "_loaded_at": time.time(),
            "_source": "api",
            "models": {mid: _model_to_dict(m) for mid, m in self._models.items()},
        }
        tmp = self.cache_path.with_suffix(".json.tmp")
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(tmp, self.cache_path)
        except OSError as exc:
            logger.warning(
                "model cache write failed: %s (каталог %s; задайте MODELS_CACHE_DIR "
                "или CacheDirectory= в unit'е)",
                exc,
                self._cache_dir,
            )
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)

    async def refresh(
        self,
        base_url: str,
        api_key: str,
        *,
        client: AsyncOpenAI | None = None,
    ) -> bool:
        own = client is None
        c = client or AsyncOpenAI(api_key=api_key, base_url=base_url)
        try:
            listing = await c.models.list()
            data = {"data": [m.model_dump() for m in listing.data]}
            parsed = self._parse_api_response(data)
            if not parsed:
                logger.warning("models API returned no matching ids")
                return False
            self._models = parsed
            self._source = "api"
            self._write_cache()
            logger.info("model catalog from API: %d", len(parsed))
            return True
        except Exception as exc:
            logger.warning("models API refresh failed: %s", exc)
            return False
        finally:
            if own:
                await c.close()

    def _parse_api_response(self, data: Any) -> dict[str, ModelInfo]:
        if not isinstance(data, dict):
            raise TypeError("/models: not a dict")
        raw_models = data.get("data")
        if not isinstance(raw_models, list):
            raise TypeError("/models: no 'data' list")
        result: dict[str, ModelInfo] = {}
        for item in raw_models:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            mid = item["id"]
            # Фильтр: только модели из текущего fallback (curated).
            # Новые модели появятся в UI после явного добавления в models.MODELS.
            if mid not in MODELS:
                continue
            try:
                result[mid] = self._parse_one(item)
            except Exception as exc:
                logger.warning("model %s: parse failed (%s) — fallback", mid, exc)
                result[mid] = MODELS[mid]
        return result

    def _parse_one(self, raw: dict[str, Any]) -> ModelInfo:
        mid = raw["id"]
        arch = raw.get("architecture") or {}
        input_modalities = arch.get("input_modalities") or []
        params = raw.get("supported_parameters") or []
        pricing = raw.get("pricing") or {}
        units = raw.get("pricing_units") or {}

        # prompt price: в /models может быть ₽/token или ₽/M — конвертируем в ₽/M
        prompt_raw = float(pricing.get("prompt") or 0.0)
        unit = (units.get("prompt") or "token").lower()
        prompt_per_m = prompt_raw * 1_000_000 if unit == "token" else prompt_raw
        # completion price пока не используется в ModelInfo — не вычисляем.

        vision = "image" in input_modalities
        file_input = "file" in input_modalities
        tools = "tools" in params
        reasoning = "reasoning" in params or "include_reasoning" in params
        reasoning_effort = "reasoning_effort" in params
        web_search = "web_search" in pricing or "web_search_options" in params
        context_window = int(raw.get("context_length") or 0)

        fb = MODELS.get(mid)
        levels = (
            fb.capabilities.reasoning_levels
            if (fb and reasoning_effort)
            else (() if not reasoning else ("low", "medium", "high", "xhigh", "max"))
        )
        return ModelInfo(
            id=mid,
            title=fb.title if fb else raw.get("name") or mid,
            description=(raw.get("description") or "")[:200]
            or (fb.description if fb else ""),
            tier=_tier_for_price(prompt_per_m),
            capabilities=ModelCapabilities(
                reasoning_levels=tuple(levels),
                vision=vision,
                file_input=file_input,
                tools=tools,
                web_search=web_search,
                context_window=context_window,
                long_context_threshold=fb.capabilities.long_context_threshold
                if fb
                else 100_000,
                context_budget=fb.capabilities.context_budget
                if fb
                else DEFAULT_CONTEXT_BUDGET,
            ),
        )


def _model_to_dict(m: ModelInfo) -> dict[str, Any]:
    return {
        "id": m.id,
        "title": m.title,
        "description": m.description,
        "tier": m.tier,
        "capabilities": {
            "reasoning_levels": list(m.capabilities.reasoning_levels),
            "vision": m.capabilities.vision,
            "file_input": m.capabilities.file_input,
            "tools": m.capabilities.tools,
            "web_search": m.capabilities.web_search,
            "context_window": m.capabilities.context_window,
            "long_context_threshold": m.capabilities.long_context_threshold,
            "context_budget": m.capabilities.context_budget,
        },
    }


# Single instance — как в agent_coder.model_catalog.
catalog = ModelCatalog()

# Для default() при пустом каталоге: первый ключ MODELS.
MODEL_IDS_FALLBACK = list(MODELS.keys())
