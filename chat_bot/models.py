"""Каталог моделей (RouterAI) и их возможности.

Источник правды — /v1/models + behavioural probe (снято 2026-11-16).
При обновлении каталога RouterAI — перепроверить capabilities и обновить
таблицу здесь; см. docs/PLAN.md §Известные ограничения.

Известные особенности (probe):
- Claude 5.5: RouterAI принимает все 5 уровней reasoning_effort, но
  reasoning_tokens в usage не репортит (всегда 0), а cost не монотонен по
  effort на сложных задачах (Opus: low=0.398, xhigh=0.328). reasoning_effort
  работает (ping: 0.05→0.22), но cost — НЕ индикатор глубины.
- DeepSeek Pro: только текст (без vision/file/web), полный sampling.
- DeepSeek Flash: text+image, без file и web, полный sampling.
- OpenAI 5.5 / Claude 5.5: temperature/top_p не в supported_parameters
  (400 при не-дефолтном значении) — не передаём.
- web_search: есть в pricing у всех, кроме DeepSeek. UI — P2 (tool-loop).
"""

from __future__ import annotations

from dataclasses import dataclass

# Все 8 моделей принимают эти уровни (probe подтвердил на 5 уровнях).
UNIVERSAL_REASONING_LEVELS: tuple[str, ...] = (
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)

# probe 2026-11-16: все 8 принимают все 5 уровней verbosity.
# Ограничение: probe не различает «принято и применено» от «принято и
# проигнорировано» (как reasoning_tokens у Claude). Кнопку показываем,
# реальное влияние на длину ответа не верифицировано.
UNIVERSAL_VERBOSITY_LEVELS: tuple[str, ...] = (
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)

# Sampling-параметры, которые принимает DeepSeek (полный набор из probe).
DEEPSEEK_SAMPLING: frozenset[str] = frozenset(
    {
        "temperature",
        "top_p",
        "top_k",
        "frequency_penalty",
        "presence_penalty",
        "repetition_penalty",
        "min_p",
        "logit_bias",
    }
)


# Сколько токенов истории держим до сжатия, если для модели не задано своё.
# Оптимум по стоимости хода при живом префиксном кэше; расчёт и таблица —
# docs/COMPRESSION_COST.md. Это НЕ ценовой тир: триггер сжатия срабатывает
# раньше тира, чтобы наценка за длину промпта не включалась.
DEFAULT_CONTEXT_BUDGET = 50_000


@dataclass(frozen=True)
class ModelCapabilities:
    reasoning_levels: tuple[str, ...] = ()
    vision: bool = False
    file_input: bool = False
    tools: bool = False
    web_search: bool = False
    structured_outputs: bool = True
    sampling_controls: frozenset[str] = frozenset()
    verbosity_levels: tuple[str, ...] = ()
    context_window: int = 0
    long_context_threshold: int = 100_000  # где начинается ценовой тир
    # Бюджет истории до сжатия — абсолютная величина, считается из цены
    # модели и стоимости события сжатия (см. docs/COMPRESSION_COST.md).
    context_budget: int = DEFAULT_CONTEXT_BUDGET
    max_output_tokens: int = 128_000  # placeholder, не верифицирован

    @property
    def reasoning(self) -> bool:
        return bool(self.reasoning_levels)

    @property
    def verbosity(self) -> bool:
        return bool(self.verbosity_levels)


@dataclass(frozen=True)
class ModelInfo:
    id: str
    title: str
    description: str
    tier: str  # "fast" | "balanced" | "premium"
    capabilities: ModelCapabilities


def _caps(
    *,
    reasoning: bool = True,
    vision: bool = True,
    file_input: bool = True,
    tools: bool = True,
    web_search: bool = True,
    structured_outputs: bool = True,
    sampling_controls: frozenset[str] = frozenset(),
    verbosity: bool = True,
    context_window: int = 1_000_000,
    long_context_threshold: int = 100_000,
    context_budget: int = DEFAULT_CONTEXT_BUDGET,
) -> ModelCapabilities:
    return ModelCapabilities(
        reasoning_levels=UNIVERSAL_REASONING_LEVELS if reasoning else (),
        vision=vision,
        file_input=file_input,
        tools=tools,
        web_search=web_search,
        structured_outputs=structured_outputs,
        sampling_controls=sampling_controls,
        verbosity_levels=UNIVERSAL_VERBOSITY_LEVELS if verbosity else (),
        context_window=context_window,
        long_context_threshold=long_context_threshold,
        context_budget=context_budget,
    )


# Порядок = порядок групп в меню (fast → balanced → premium).
MODELS: dict[str, ModelInfo] = {
    # --- 🚀 fast ---
    "deepseek/deepseek-v4.1-flash-1017": ModelInfo(
        id="deepseek/deepseek-v4.1-flash-1017",
        title="DeepSeek V4.1 Flash",
        description="Самая дешёвая. Быстрая, vision, без file/web.",
        tier="fast",
        capabilities=_caps(
            file_input=False,
            web_search=False,
            sampling_controls=DEEPSEEK_SAMPLING,
            context_window=1_048_576,
            long_context_threshold=128_000,
            context_budget=70_000,
        ),
    ),
    "anthropic/claude-haiku-5.5": ModelInfo(
        id="anthropic/claude-haiku-5.5",
        title="Claude Haiku 5.5",
        description="Быстрая и дешёвая. Простые вопросы, черновики, сводки.",
        tier="fast",
        capabilities=_caps(context_window=1_000_000, context_budget=45_000),
    ),
    "openai/gpt-6-luna-pro": ModelInfo(
        id="openai/gpt-6-luna-pro",
        title="GPT-6 Luna Pro",
        description="Цена как у Haiku, но реальный reasoning и полный toolset.",
        tier="fast",
        capabilities=_caps(
            context_window=1_050_000,
            long_context_threshold=272_000,
            context_budget=45_000,
        ),
    ),
    # --- ⚖️ balanced ---
    "deepseek/deepseek-v4-pro-0813": ModelInfo(
        id="deepseek/deepseek-v4-pro-0813",
        title="DeepSeek V4 Pro",
        description="Средняя цена. Только текст и tools (без vision/web).",
        tier="balanced",
        capabilities=_caps(
            vision=False,
            file_input=False,
            web_search=False,
            sampling_controls=DEEPSEEK_SAMPLING,
            context_window=1_048_576,
            long_context_threshold=128_000,
            context_budget=65_000,
        ),
    ),
    "openai/gpt-6.1-terra-pro": ModelInfo(
        id="openai/gpt-6.1-terra-pro",
        title="GPT-6.1 Terra Pro",
        description="Дорогая, полный toolset, сильный reasoning.",
        tier="balanced",
        capabilities=_caps(
            context_window=1_050_000,
            long_context_threshold=272_000,
            context_budget=50_000,
        ),
    ),
    "anthropic/claude-sonnet-5.5": ModelInfo(
        id="anthropic/claude-sonnet-5.5",
        title="Claude Sonnet 5.5",
        description="Баланс скорости и качества. Большинство задач.",
        tier="balanced",
        capabilities=_caps(context_window=1_000_000, context_budget=50_000),
    ),
    "openai/gpt-6.1-sol-pro": ModelInfo(
        id="openai/gpt-6.1-sol-pro",
        title="GPT-6.1 Sol Pro",
        description="Топовая OpenAI. Дорогая, полный toolset.",
        tier="balanced",
        capabilities=_caps(
            context_window=1_050_000,
            long_context_threshold=272_000,
            context_budget=50_000,
        ),
    ),
    # --- 💎 premium ---
    "anthropic/claude-opus-5.5": ModelInfo(
        id="anthropic/claude-opus-5.5",
        title="Claude Opus 5.5",
        description="Максимальное качество. Сложный анализ и код.",
        tier="premium",
        capabilities=_caps(context_window=1_000_000, context_budget=45_000),
    ),
}

MODEL_IDS: tuple[str, ...] = tuple(MODELS)
TIERS: tuple[str, ...] = ("fast", "balanced", "premium")
TIER_TITLES: dict[str, str] = {
    "fast": "🚀 Быстрые",
    "balanced": "⚖️ Сбалансированные",
    "premium": "💎 Мощные",
}


def get_model(model_id: str) -> ModelInfo | None:
    return MODELS.get(model_id)


def model_index(model_id: str) -> int | None:
    try:
        return list(MODELS).index(model_id)
    except ValueError:
        return None
