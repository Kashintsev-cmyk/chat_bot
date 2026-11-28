"""Получение точной статистики генерации из RouterAI."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class GenerationUsage:
    generation_id: str
    session_id: str
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cost: float


def _non_negative_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"Некорректное поле RouterAI: {field}")
    return value


def _non_negative_float(value: object, field: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"Некорректное поле RouterAI: {field}")
    return float(value)


def parse_generation(payload: object, expected_id: str) -> GenerationUsage:
    """Проверить и разобрать безопасные поля ответа GET /v1/generation."""
    if not isinstance(payload, dict):
        raise ValueError("Некорректный ответ RouterAI")
    data = payload.get("data")
    if not isinstance(data, dict) or data.get("id") != expected_id:
        raise ValueError("ID генерации в ответе RouterAI не совпадает")

    raw_usage = data.get("usage")
    if not isinstance(raw_usage, dict):
        raise ValueError("В ответе RouterAI отсутствует usage")

    session_id = data.get("session_id", "")
    if not isinstance(session_id, str):
        raise ValueError("Некорректный session_id RouterAI")

    return GenerationUsage(
        generation_id=expected_id,
        session_id=session_id,
        input_tokens=_non_negative_int(
            raw_usage.get("input_tokens"), "usage.input_tokens"
        ),
        cached_input_tokens=_non_negative_int(
            raw_usage.get("input_cached_tokens", 0),
            "usage.input_cached_tokens",
        ),
        output_tokens=_non_negative_int(
            raw_usage.get("output_tokens"), "usage.output_tokens"
        ),
        reasoning_tokens=_non_negative_int(
            raw_usage.get("output_reasoning_tokens", 0),
            "usage.output_reasoning_tokens",
        ),
        cost=_non_negative_float(data.get("total_cost"), "total_cost"),
    )


def fetch_generation(
    base_url: str,
    api_key: str,
    generation_id: str,
    *,
    timeout: float = 10,
) -> GenerationUsage:
    """Запросить конкретную генерацию; секреты и тело ошибок не логируются."""
    parsed_base = urlsplit(base_url)
    if parsed_base.scheme != "https" or not parsed_base.hostname:
        raise ValueError("RouterAI base URL must use HTTPS")
    url = f"{base_url.rstrip('/')}/generation?{urlencode({'id': generation_id})}"
    request = Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:  # nosec B310
            payload = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(
            f"RouterAI generation lookup returned HTTP {exc.code}"
        ) from None
    return parse_generation(payload, generation_id)
