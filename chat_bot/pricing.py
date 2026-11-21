"""Стоимость запросов в рублях (RouterAI).

Источник чисел — каталог RouterAI (`/models`, поле `pricing`, ×1e6 → ₽/1M).
Проверено на живом API 2026-11-21.

Формула:

    cost = (uncached_in * input_price
            + cached_in * cache_read_price
            + out * output_price) / 1e6 * tier_factor

- `cache_read_price` — цена токена, прочитанного из префиксного кэша: у
  RouterAI она на порядок ниже обычной (Haiku: ₽1.07 против ₽10.68).
- long-context тир (`variable_pricings` с `type == "prompt-threshold"`):
  когда input запроса превышает порог, провайдер пересчитывает ВСЮ ставку,
  а не только превышение, — поэтому итог множится на factor. Порог и
  множитель РАЗНЫЕ у моделей: Claude Haiku 5.5 — 100K ×5, OpenAI GPT-6/6.1 —
  272K ×2. У Claude Sonnet/Opus 5.5 тира нет вовсе, а у DeepSeek тир
  `time-of-day` (пиковая цена по времени суток) — к длине промпта он
  отношения не имеет, поэтому наценки за длину у DeepSeek быть не должно.
- модель без тарифа даёт None (стоимость неизвестна), а не 0.

Два разных порога, которые легко перепутать:

- `long_context_threshold()` — где провайдер начинает считать дороже;
- `compression_budget()` — сколько токенов истории ДЕРЖИМ до сжатия.

Бюджет считается из цены модели и стоимости события сжатия (см.
docs/COMPRESSION_COST.md) и всегда зажимается ниже тира с зазором
`TIER_SAFETY_GAP`: сжатие взводится по ОЦЕНКЕ токенов, а тир считается по
факту, поэтому без зазора запрос успевает попасть в тир и умножает всю
ставку. У моделей без ценового тира бюджет берётся из реестра как есть —
там удорожания за длину промпта нет вовсе (DeepSeek: тир `time-of-day`).
"""

from __future__ import annotations

from dataclasses import dataclass

from chat_bot.models import DEFAULT_CONTEXT_BUDGET, get_model

# Порог по умолчанию: у Claude 5.5 (кроме Haiku) — 100K, тира нет.
LONG_CONTEXT_THRESHOLD = 100_000

# Зазор между триггером сжатия и порогом ценового тира. Сжатие взводится по
# ОЦЕНКЕ токенов (estimate_tokens врёт до 30%), а тир провайдер считает по
# факту. Без зазора оценка «чуть ниже тира» пропускает запрос в тир, и вся
# ставка умножается — цена одного хода перекрывает экономию от сжатия.
TIER_SAFETY_GAP = 20_000
LONG_CONTEXT_FACTOR = 5.0


@dataclass(frozen=True)
class Tariff:
    input_price: float  # ₽ за 1M входных токенов (кэш-промах)
    output_price: float  # ₽ за 1M выходных токенов
    cache_read_price: float = 0.0  # ₽ за 1M токенов, прочитанных из кэша


@dataclass(frozen=True)
class LongContextTier:
    """Ценовой тир: выше `threshold` вся ставка умножается на `factor`."""

    threshold: int
    factor: float


# Цены RouterAI, ₽ за 1M токенов (input / output / cache_read), 2026-11-21.
TARIFFS: dict[str, Tariff] = {
    "deepseek/deepseek-v4.1-flash-1017": Tariff(5.288997, 29.383318, 0.293833),
    "anthropic/claude-haiku-5.5": Tariff(10.684843, 53.424215, 1.068484),
    "openai/gpt-6-luna-pro": Tariff(10.684843, 53.424215, 1.068484),
    "deepseek/deepseek-v4-pro-0813": Tariff(19.74559, 59.23677, 0.628269),
    "openai/gpt-6.1-terra-pro": Tariff(106.84843, 534.24215, 5.342422),
    "anthropic/claude-sonnet-5.5": Tariff(213.69686, 1068.4843, 10.684843),
    "openai/gpt-6.1-sol-pro": Tariff(213.69686, 1068.4843, 10.684843),
    "anthropic/claude-opus-5.5": Tariff(427.39372, 2136.9686, 21.369686),
}

# Модели, у которых есть тир по длине промпта (`variable_pricings`).
# Sonnet/Opus — плоская цена; DeepSeek — тир по времени суток, не по длине.
LONG_CONTEXT_TIERS: dict[str, LongContextTier] = {
    "anthropic/claude-haiku-5.5": LongContextTier(threshold=100_000, factor=5.0),
    "openai/gpt-6-luna-pro": LongContextTier(threshold=272_000, factor=2.0),
    "openai/gpt-6.1-terra-pro": LongContextTier(threshold=272_000, factor=2.0),
    "openai/gpt-6.1-sol-pro": LongContextTier(threshold=272_000, factor=2.0),
}


def long_context_threshold(model: str) -> int:
    """Порог сжатия из реестра моделей; 100K — если модель неизвестна."""
    info = get_model(model)
    if info is None:
        return LONG_CONTEXT_THRESHOLD
    return info.capabilities.long_context_threshold


def long_context_tier(model: str) -> LongContextTier | None:
    """Ценовой тир модели по длине промпта; None — наценки за длину нет."""
    return LONG_CONTEXT_TIERS.get(model)


def compression_budget(model: str) -> int:
    """Сколько токенов истории держим до сжатия, для этой модели.

    Берём `context_budget` из реестра (посчитан из цены и стоимости события
    сжатия, см. docs/COMPRESSION_COST.md) и зажимаем ниже ценового тира с
    зазором `TIER_SAFETY_GAP`: триггер обязан сработать ДО того, как запрос
    попадёт в тир, иначе вся ставка умножится и один ход съест экономию.

    Модель без тира наценки получает бюджет как есть — сжимать её раньше
    незачем, там удорожания за длину промпта нет вовсе.
    """
    info = get_model(model)
    budget = (
        info.capabilities.context_budget if info is not None else DEFAULT_CONTEXT_BUDGET
    )
    tier = LONG_CONTEXT_TIERS.get(model)
    if tier is None:
        return budget
    return min(budget, tier.threshold - TIER_SAFETY_GAP)


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    threshold: int | None = None,
    cache_read_tokens: int = 0,
) -> float | None:
    """Оценка стоимости запроса в ₽. None — тариф модели неизвестен.

    `cache_read_tokens` — прочитано из префиксного кэша (тарифицируется
    дешевле); зажимается к `input_tokens`, больше прочитать нельзя.

    `threshold` — явный порог удорожания вместо тира модели; None — взять
    порог и множитель из `LONG_CONTEXT_TIERS`. Модель без тира наценки не
    получает ни при каком пороге.
    """
    tariff = TARIFFS.get(model)
    if tariff is None:
        return None
    tier = LONG_CONTEXT_TIERS.get(model)
    if tier is None:
        factor = 1.0
    else:
        limit = tier.threshold if threshold is None else threshold
        factor = tier.factor if input_tokens > limit else 1.0
    cached = min(max(cache_read_tokens, 0), max(input_tokens, 0))
    uncached = max(input_tokens, 0) - cached
    raw = (
        uncached * tariff.input_price
        + cached * tariff.cache_read_price
        + output_tokens * tariff.output_price
    )
    return raw / 1_000_000 * factor
