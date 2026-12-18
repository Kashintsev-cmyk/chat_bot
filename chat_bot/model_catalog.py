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
from dataclasses import replace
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

# Версию бампаем при несовместимом изменении полей ModelInfo,
# чтобы старый кэш не подсовывал дефолты вместо новых полей.
_CACHE_VERSION = 4  # 4: reasoning-флаги из реестра, а не из endpoints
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
        reasoning_effort=bool(caps_raw.get("reasoning_effort", True)),
        vision=bool(caps_raw.get("vision", False)),
        file_input=bool(caps_raw.get("file_input", False)),
        tools=bool(caps_raw.get("tools", False)),
        web_search=bool(caps_raw.get("web_search", False)),
        context_window=int(caps_raw.get("context_window", 0)),
        long_context_threshold=int(caps_raw.get("long_context_threshold", 100_000)),
        context_budget=int(caps_raw.get("context_budget", DEFAULT_CONTEXT_BUDGET)),
        max_output_tokens=int(caps_raw.get("max_output_tokens", 128_000)),
        max_prompt_tokens=int(caps_raw.get("max_prompt_tokens", 0)),
    )
    return ModelInfo(
        id=data["id"],
        title=data["title"],
        description=data.get("description", ""),
        tier=data.get("tier", "balanced"),
        capabilities=caps,
        provider_prices={
            str(name): (float(v[0]), float(v[1]), float(v[2]))
            for name, v in (data.get("provider_prices") or {}).items()
        },
        tod_windows=tuple(
            (
                tuple(str(d) for d in w[0]) if w[0] else None,
                int(w[1]),
                int(w[2]),
                float(w[3]),
                float(w[4]),
                float(w[5]),
            )
            for w in (data.get("tod_windows") or ())
        ),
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
            # Точные capability-флаги и лимиты есть только в
            # /models/{id}/endpoints: /models отдаёт АГРЕГАТ
            # supported_parameters по всем провайдерам и обещает параметры,
            # которых нет ни у одного endpoint (agg ⊃ union).
            await self._refresh_endpoints(c, parsed)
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

    async def _refresh_endpoints(
        self, client: AsyncOpenAI, models: dict[str, ModelInfo]
    ) -> None:
        """Дополнить модели данными из ``/models/{id}/endpoints``.

        Зачем: ``/models`` отдаёт агрегат ``supported_parameters`` по всем
        провайдерам, поэтому «модель поддерживает параметр» там означает
        «хоть один провайдер поддерживает». Балансировщик может увести запрос
        на любой endpoint, так что реальная поддержка — это ПЕРЕСЕЧЕНИЕ.

        Ошибка по отдельной модели не фатальна: остаются данные из ``/models``
        (как в agent-coder, где это A18).
        """
        for mid, info in models.items():
            try:
                payload = await client.get(f"/models/{mid}/endpoints", cast_to=dict)
            except Exception as exc:
                logger.info("endpoints %r: недоступны (%s)", mid, exc)
                continue
            try:
                models[mid] = self._merge_endpoints(info, payload)
            except Exception as exc:
                logger.warning("endpoints %r: разбор не удался (%s)", mid, exc)

    @staticmethod
    def _endpoint_list(payload: Any) -> list[dict[str, Any]]:
        """``data`` в ответе endpoints — объект с массивом ``endpoints``."""
        if not isinstance(payload, dict):
            return []
        data = payload.get("data")
        if not isinstance(data, dict):
            return []
        eps = data.get("endpoints")
        return [e for e in eps if isinstance(e, dict)] if isinstance(eps, list) else []

    def _merge_endpoints(self, info: ModelInfo, payload: Any) -> ModelInfo:
        """Наложить данные endpoints на модель из ``/models``.

        Capability-флаги — по ПЕРЕСЕЧЕНИЮ endpoint'ов, `web_search` — по
        ОБЪЕДИНЕНИЮ (важно, есть ли поиск хоть где-то: конкретного
        провайдера выбирает роутер).
        """
        eps = self._endpoint_list(payload)
        if not eps:
            return info

        param_sets = [set(e.get("supported_parameters") or []) for e in eps]
        universal = set.intersection(*param_sets) if param_sets else set()

        web_search = any(
            "web_search" in (e.get("pricing") or {})
            or "web_search_options" in (e.get("supported_parameters") or [])
            for e in eps
        )

        completion_limits = [
            e["max_completion_tokens"]
            for e in eps
            if isinstance(e.get("max_completion_tokens"), int)
            and e["max_completion_tokens"] > 0
        ]
        prompt_limits = [
            e["max_prompt_tokens"]
            for e in eps
            if isinstance(e.get("max_prompt_tokens"), int)
            and e["max_prompt_tokens"] > 0
        ]

        caps = replace(
            info.capabilities,
            tools="tools" in universal,
            # reasoning_effort НЕ берём из endpoints: проба 2026-12-18 показала
            # расхождение в обе стороны (у Claude и Luna 0/N, а параметр
            # работает; у Gemini заявлен, а не применяется). Источник правды —
            # реестр models.py, проверенный пробой.
            reasoning_effort=info.capabilities.reasoning_effort,
            # Поле называется verbosity_levels (verbosity — свойство-геттер).
            # Если параметр не принимает НИ один провайдер, уровней нет —
            # кнопка Verbosity не показывается.
            verbosity_levels=(
                info.capabilities.verbosity_levels if "verbosity" in universal else ()
            ),
            web_search=web_search,
            # Уровни reasoning (наличие градации) НЕ обнуляем: reasoning_levels
            # отвечает на вопрос «модель вообще рассуждает» и рисует бейдж 🧠.
            # Градация усилий — отдельный флаг reasoning_effort, по нему
            # гейтятся кнопка /reasoning и отправка параметра.
            max_output_tokens=(
                min(completion_limits)
                if completion_limits
                else info.capabilities.max_output_tokens
            ),
            max_prompt_tokens=min(prompt_limits) if prompt_limits else 0,
        )
        return replace(
            info,
            capabilities=caps,
            # B7: ставки всех провайдеров модели и окна «время суток» с базой
            # того провайдера, которому окно принадлежит.
            provider_prices=self._extract_provider_prices(eps),
            tod_windows=self._extract_tod(eps),
        )

    @staticmethod
    def _extract_provider_prices(
        eps: list[dict[str, Any]],
    ) -> dict[str, tuple[float, float, float]]:
        """B7: ставки всех провайдеров модели из endpoints.

        Возвращает ``provider_name -> (вход, выход, кэш-чтение)`` в ₽/1M.
        Нужно потому, что цена в ``/models`` принадлежит одному провайдеру, а
        фактический провайдер ответа известен только из тела ответа
        (top-level ``provider``). Чтобы посчитать по ЕГО ставке, нужна карта.

        Endpoint без ``provider_name`` или без цены входа пропускается:
        применить такую запись всё равно нельзя.
        """
        prices: dict[str, tuple[float, float, float]] = {}
        for e in eps:
            name = e.get("provider_name")
            pricing = e.get("pricing") or {}
            prompt = pricing.get("prompt")
            if not isinstance(name, str) or not name.strip() or not prompt:
                continue
            try:
                prompt_rub = float(prompt) * 1_000_000
                completion_rub = float(pricing.get("completion") or 0.0) * 1_000_000
                cache_rub = float(pricing.get("input_cache_read") or 0.0) * 1_000_000
            except (TypeError, ValueError):
                continue
            prices[name.strip()] = (
                round(prompt_rub, 6),
                round(completion_rub, 6),
                round(cache_rub, 6),
            )
        return prices

    @staticmethod
    def _extract_tod(
        eps: list[dict[str, Any]],
    ) -> tuple[tuple[tuple[str, ...] | None, int, int, float, float, float], ...]:
        """Окна тарифа «время суток» (``variable_pricings``, type=time-of-day).

        Формат окна: ``(дни_utc|None, час_от, час_до, вход_f, выход_f, база_₽/1M)``.

        ``utc_start``/``utc_end`` приходят в сотнях часов (0, 100, 1400 → 0:00,
        1:00, 14:00 UTC); ``utc_end == 0`` означает «до конца суток» (24:00).
        ``utc_days`` — список дней недели или ``None`` (= все дни).

        Множители считаются от базы ТОГО провайдера, которому принадлежит
        окно, поэтому база едет вместе с окном: применить её к чужой ставке
        нельзя (см. ``ModelInfo.tod_windows``).
        """
        windows: list[tuple[tuple[str, ...] | None, int, int, float, float, float]] = []
        for e in eps:
            pricing = e.get("pricing") or {}
            base_prompt = pricing.get("prompt")
            base_completion = pricing.get("completion")
            if not base_prompt:
                continue
            for vp in e.get("variable_pricings") or []:
                if not isinstance(vp, dict) or vp.get("type") != "time-of-day":
                    continue
                start = vp.get("utc_start")
                end = vp.get("utc_end")
                price = vp.get("prompt")
                if not isinstance(start, int) or not isinstance(end, int) or not price:
                    continue
                in_factor = float(price) / float(base_prompt)
                out_factor = in_factor
                completion = vp.get("completion")
                if completion and base_completion:
                    out_factor = float(completion) / float(base_completion)
                days_raw = vp.get("utc_days")
                days = (
                    tuple(str(d).lower() for d in days_raw)
                    if isinstance(days_raw, list) and days_raw
                    else None
                )
                windows.append(
                    (
                        days,
                        start // 100,
                        (end // 100) if end else 24,
                        round(in_factor, 6),
                        round(out_factor, 6),
                        round(float(base_prompt) * 1_000_000, 6),
                    )
                )
        return tuple(windows)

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
        web_search = "web_search" in pricing or "web_search_options" in params
        context_window = int(raw.get("context_length") or 0)

        fb = MODELS.get(mid)
        levels = (
            fb.capabilities.reasoning_levels
            if fb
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
                # Агрегат /models обещает reasoning_effort почти всем; точное
                # значение приходит из endpoints (_merge_endpoints). Здесь —
                # значение fallback'а, чтобы не потерять его между шагами.
                reasoning_effort=fb.capabilities.reasoning_effort if fb else False,
                # Уровни verbosity берём из реестра: сам /models их не отдаёт,
                # а `_merge_endpoints` восстанавливает их отсюда же. Без этой
                # строки кнопка Verbosity пропадала бы при каждом успешном
                # обновлении каталога из API.
                verbosity_levels=fb.capabilities.verbosity_levels if fb else (),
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
                max_output_tokens=fb.capabilities.max_output_tokens if fb else 128_000,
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
            "reasoning_effort": m.capabilities.reasoning_effort,
            "max_output_tokens": m.capabilities.max_output_tokens,
            "max_prompt_tokens": m.capabilities.max_prompt_tokens,
        },
        "provider_prices": {name: list(v) for name, v in m.provider_prices.items()},
        "tod_windows": [
            [list(w[0]) if w[0] is not None else None, *w[1:]] for w in m.tod_windows
        ],
    }


# Single instance — как в agent_coder.model_catalog.
catalog = ModelCatalog()

# Для default() при пустом каталоге: первый ключ MODELS.
MODEL_IDS_FALLBACK = list(MODELS.keys())
