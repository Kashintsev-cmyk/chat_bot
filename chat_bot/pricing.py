"""Стоимость запросов в рублях (RouterAI).

Логика повторяет agent-coder (agent/compression.py, models.py):
- цены в ₽ за 1M токенов: cost = (in * input_price + out * output_price) / 1e6;
- long-context тир: если суммарный input запроса > LONG_CONTEXT_THRESHOLD,
  провайдер пересчитывает ВСЮ ставку (не только превышение), поэтому
  итог умножается на LONG_CONTEXT_FACTOR;
- модель без тарифа даёт None (стоимость неизвестна), а не 0.
"""

from __future__ import annotations

from dataclasses import dataclass

LONG_CONTEXT_THRESHOLD = 100_000
LONG_CONTEXT_FACTOR = 5.0


@dataclass(frozen=True)
class Tariff:
    input_price: float  # ₽ за 1M входных токенов
    output_price: float  # ₽ за 1M выходных токенов


# Haiku и Sonnet — из agent-coder/agent_coder/models.py.
# Opus 5.5 — из каталога RouterAI (/api/v1/models, pricing * 1e6, в ₽).
TARIFFS: dict[str, Tariff] = {
    "anthropic/claude-haiku-5.5": Tariff(input_price=10.55, output_price=52.73),
    "anthropic/claude-sonnet-5.5": Tariff(input_price=217.78, output_price=1088.88),
    "anthropic/claude-opus-5.5": Tariff(input_price=427.19, output_price=2135.94),
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float | None:
    """Оценка стоимости запроса в ₽. None — тариф модели неизвестен."""
    tariff = TARIFFS.get(model)
    if tariff is None:
        return None
    factor = LONG_CONTEXT_FACTOR if input_tokens > LONG_CONTEXT_THRESHOLD else 1.0
    raw = input_tokens * tariff.input_price + output_tokens * tariff.output_price
    return raw / 1_000_000 * factor
