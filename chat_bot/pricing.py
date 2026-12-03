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
from datetime import UTC, datetime
from typing import Any

from chat_bot.model_catalog import catalog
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
    """Ценовой тир по длине промпта.

    Выше `threshold` провайдер пересчитывает ВСЮ ставку, а не только
    превышение. Множители для входа и выхода РАЗНЫЕ: у OpenAI GPT-6/6.1
    (>272K) вход ×2, а выход только ×1.5 — если применить входной множитель
    к выходу, оценка стоимости завышается на четверть.
    """

    threshold: int
    input_factor: float
    # None — множитель выхода равен входному (как у Claude Haiku: ×5/×5).
    output_factor: float | None = None

    @property
    def factor(self) -> float:
        """Множитель входа. Оставлен для обратной совместимости вызовов."""
        return self.input_factor

    @property
    def output_multiplier(self) -> float:
        return self.input_factor if self.output_factor is None else self.output_factor


# Цены RouterAI, ₽ за 1M токенов (input / output / cache_read), 2026-11-21.
TARIFFS: dict[str, Tariff] = {
    "google/gemini-3.1-flash-lite": Tariff(26.988845, 161.93307, 2.6988845),
    "qwen/qwen3-coder": Tariff(32.386614, 107.95538, 10.795538),
    "deepseek/deepseek-v4.1-flash-1017": Tariff(5.288997, 29.383318, 0.293833),
    "anthropic/claude-haiku-5.5": Tariff(10.684843, 53.424215, 1.068484),
    "openai/gpt-6-luna": Tariff(10.684843, 53.424215, 1.068484),
    "deepseek/deepseek-v4-pro-0813": Tariff(19.74559, 59.23677, 0.628269),
    "openai/gpt-6.1-terra": Tariff(106.84843, 534.24215, 5.342422),
    "anthropic/claude-sonnet-5.5": Tariff(213.69686, 1068.4843, 10.684843),
    "openai/gpt-6.1-sol": Tariff(213.69686, 1068.4843, 10.684843),
    "anthropic/claude-opus-5.5": Tariff(427.39372, 2136.9686, 21.369686),
}

# Модели, у которых есть тир по длине промпта (`variable_pricings`).
# Sonnet/Opus — плоская цена; DeepSeek — тир по времени суток, не по длине.
# Множители раздельные: у OpenAI GPT-6/6.1 выше 272K вход дорожает в 2 раза,
# а выход — только в 1.5 (endpoints: prompt-threshold, 2026-11-21).
LONG_CONTEXT_TIERS: dict[str, LongContextTier] = {
    "anthropic/claude-haiku-5.5": LongContextTier(threshold=100_000, input_factor=5.0),
    "openai/gpt-6-luna": LongContextTier(
        threshold=272_000, input_factor=2.0, output_factor=1.5
    ),
    "openai/gpt-6.1-terra": LongContextTier(
        threshold=272_000, input_factor=2.0, output_factor=1.5
    ),
    "openai/gpt-6.1-sol": LongContextTier(
        threshold=272_000, input_factor=2.0, output_factor=1.5
    ),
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

    Отдельно учитывается лимит ВХОДА провайдера (`max_prompt_tokens`): он
    может быть меньше окна модели (у GPT-6* окно 1 050 000, а вход — 922 000,
    остальное зарезервировано под ответ). Бюджет выше этого лимита означал бы
    гарантированный 400 context-length уже после оплаты промпта.
    """
    info = get_model(model)
    budget = (
        info.capabilities.context_budget if info is not None else DEFAULT_CONTEXT_BUDGET
    )
    if info is not None and info.capabilities.max_prompt_tokens > 0:
        budget = min(budget, info.capabilities.max_prompt_tokens - TIER_SAFETY_GAP)
    tier = LONG_CONTEXT_TIERS.get(model)
    if tier is None:
        return max(budget, 1000)
    return max(min(budget, tier.threshold - TIER_SAFETY_GAP), 1000)


def _provider_rate(m: Any, provider: str) -> tuple[float, float, float] | None:
    """Ставка провайдера ``(вход, выход, кэш-чтение)`` в ₽/1M, либо ``None``.

    ``None`` — считать по ``TARIFFS``: провайдер не передан, не отвечал или его
    нет в карте ставок модели.
    """
    if not provider:
        return None
    entry = m.provider_prices.get(provider)
    if not entry:
        return None
    try:
        return float(entry[0]), float(entry[1]), float(entry[2])
    except (TypeError, ValueError, IndexError):
        return None


def _tod_factors(
    m: Any, when: datetime | None = None, provider: str = ""
) -> tuple[float, float]:
    """Множители тарифа «время суток» ``(вход, выход)`` для момента ``when`` (UTC).

    Окна принадлежат ФАКТИЧЕСКОМУ провайдеру ответа: множитель применяется
    только если его база совпадает со ставкой этого провайдера. Без провайдера
    или без его ставки — плоская цена (1.0, 1.0): чужой множитель на чужой
    ставке давал бы выдуманную цифру.
    """
    if not m.tod_windows or not provider:
        return 1.0, 1.0
    rate = _provider_rate(m, provider)
    if rate is None:
        return 1.0, 1.0
    base_price = rate[0]
    if when is None:
        when = datetime.now(UTC)
    elif when.tzinfo is not None:
        when = when.astimezone(UTC)
    day = when.strftime("%A").lower()
    hour = when.hour
    for days, h_from, h_to, in_f, out_f, base in m.tod_windows:
        if days is not None and day not in days:
            continue
        if not (h_from <= hour < h_to):
            continue
        if base <= 0 or abs(base - base_price) > max(1e-9, base_price * 1e-6):
            return 1.0, 1.0
        return in_f, out_f
    return 1.0, 1.0


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    threshold: int | None = None,
    cache_read_tokens: int = 0,
    provider: str = "",
    when: datetime | None = None,
) -> float | None:
    """Оценка стоимости запроса в ₽. None — тариф модели неизвестен.

    `cache_read_tokens` — прочитано из префиксного кэша (тарифицируется
    дешевле); зажимается к `input_tokens`, больше прочитать нельзя.

    `threshold` — явный порог удорожания вместо тира модели; None — взять
    порог и множители из `LONG_CONTEXT_TIERS`. Модель без тира наценки не
    получает ни при каком пороге.

    Множители входа и выхода применяются РАЗДЕЛЬНО: у OpenAI GPT-6/6.1 выше
    272K вход дорожает вдвое, а выход — в 1.5 раза. Пока вход считался по
    одному множителю с выходом, оценка на этих моделях завышалась.
    """
    tariff = TARIFFS.get(model)
    if tariff is None:
        return None
    # B7: ставка и окна tod — фактического провайдера ответа, если известен.
    info = catalog.get(model)
    if info is not None:
        rate = _provider_rate(info, provider)
        if rate is not None:
            tariff = Tariff(rate[0], rate[1], rate[2])
        tod_in, tod_out = _tod_factors(info, when, provider)
    else:
        tod_in, tod_out = 1.0, 1.0
    tier = LONG_CONTEXT_TIERS.get(model)
    if tier is None:
        input_factor = 1.0
        output_factor = 1.0
    else:
        limit = tier.threshold if threshold is None else threshold
        if input_tokens > limit:
            input_factor = tier.input_factor
            output_factor = tier.output_multiplier
        else:
            input_factor = 1.0
            output_factor = 1.0
    cached = min(max(cache_read_tokens, 0), max(input_tokens, 0))
    uncached = max(input_tokens, 0) - cached
    input_cost = uncached * tariff.input_price + cached * tariff.cache_read_price
    output_cost = output_tokens * tariff.output_price
    return (
        input_cost * input_factor * tod_in + output_cost * output_factor * tod_out
    ) / 1_000_000
