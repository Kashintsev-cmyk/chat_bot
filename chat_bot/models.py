"""Каталог моделей (RouterAI) и их возможности.

Источник правды — /v1/models + behavioural probe (снято 2026-11-16).
При обновлении каталога RouterAI — перепроверить capabilities и обновить
таблицу здесь; см. docs/PLAN.md §Известные ограничения.

Известные особенности (probe):
- reasoning_effort: проба 2026-12-18 (scripts/probe_reasoning.py, уровни
  none/low/high/max/bogus, у Claude по 3 повтора) — флаги ниже подтверждены
  ею, а НЕ метаданными RouterAI (/models и endpoints ошибаются в обе стороны):
  * применяется: DeepSeek Flash, GPT-6 Luna, GPT-6.2 Sol, Claude Fable
    (токены рассуждения растут с уровнем), Claude Haiku/Sonnet/Opus
    (reasoning_tokens не репортятся, но длина текста рассуждения растёт;
    у Sonnet заметен только уровень max, у Haiku и Opus low≈high);
  * не применяется: Gemini 4 Hydrogen/Neon — рассуждение включено всегда,
    уровни ничего не меняют, none его не отключает, мусорный уровень принят;
  * `none` (отключить рассуждение) работает у DeepSeek Flash и GPT-6 Luna,
    у остальных отклоняется провайдером или не имеет эффекта.
- Claude 5.5: reasoning_tokens в usage не репортится (всегда 0), cost не
  монотонен по effort на сложных задачах — cost НЕ индикатор глубины.
- DeepSeek Pro: только текст (без vision/file/web), полный sampling.
- DeepSeek Flash: text+image, без file и web, полный sampling.
- OpenAI 5.5 / Claude 5.5: temperature/top_p не в supported_parameters
  (400 при не-дефолтном значении) — не передаём.
- Веб-поиск RouterAI подключается плагином `web` через `extra_body`; доступен только моделям с `capabilities.web_search` и управляется из Telegram/Web UI.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Базовые уровни reasoning_effort (probe: принимаются всеми моделями с градацией).
UNIVERSAL_REASONING_LEVELS: tuple[str, ...] = (
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)
# `none` отключает рассуждение целиком — только DeepSeek Flash и GPT-6 Luna.
REASONING_LEVELS_WITH_NONE: tuple[str, ...] = ("none", *UNIVERSAL_REASONING_LEVELS)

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
    # Лимит ВХОДА провайдера (`endpoints.max_prompt_tokens`). Может быть
    # меньше `context_window`: у gpt-6* окно 1 050 000, а вход — 922 000
    # (остальное зарезервировано под ответ). 0 — неизвестен.
    max_prompt_tokens: int = 0
    # Принимает ли модель ГРАДАЦИЮ reasoning_effort. Отдельно от `reasoning`:
    # у Claude 5.5 и GPT-6* reasoning есть, а уровня усилий нет (0/N
    # endpoint'ов) — отправлять параметр бессмысленно, и UI не должен его
    # предлагать (probe RouterAI 2026-11-21: параметр молча игнорируется).
    reasoning_effort: bool = True

    @property
    def reasoning(self) -> bool:
        return bool(self.reasoning_levels)

    @property
    def reasoning_grading(self) -> bool:
        """Есть ли у модели РЕАЛЬНАЯ градация reasoning_effort.

        Два условия сразу: уровни объявлены и провайдеры принимают параметр
        (`endpoints.supported_parameters`, пересечение). У Claude 5.5 и
        GPT-6* reasoning есть, а градации нет (0/N endpoint'ов), поэтому
        кнопка /reasoning и отправка параметра гейтятся этим свойством.
        """
        return self.reasoning_effort and bool(self.reasoning_levels)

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

    # B7: цена в ``/models`` принадлежит ОДНОМУ провайдеру, а фактический
    # провайдер ответа известен только из тела ответа (top-level ``provider``).
    # Здесь — карта ``provider_name -> (вход, выход, кэш-чтение)`` в ₽/1M из
    # ``/models/{id}/endpoints``: только по ней можно взять ЕГО ставку.
    # Пусто, пока endpoints не получены (тогда считается цена ``/models``).
    provider_prices: dict[str, tuple[float, float, float]] = field(default_factory=dict)
    # Окна тарифа «время суток» (``variable_pricings``, type=time-of-day):
    # ``(дни_utc|None, час_от, час_до, вход_f, выход_f, база_₽/1M)``.
    # База едет вместе с окном: множитель, посчитанный от ставки одного
    # провайдера, нельзя применить к ставке другого.
    tod_windows: tuple[
        tuple[tuple[str, ...] | None, int, int, float, float, float], ...
    ] = ()


def _caps(
    *,
    reasoning: bool = True,
    reasoning_effort: bool = False,
    reasoning_levels: tuple[str, ...] = UNIVERSAL_REASONING_LEVELS,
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
        reasoning_levels=reasoning_levels if reasoning else (),
        reasoning_effort=reasoning_effort,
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
            # probe 2026-12-18: уровни применяются, none отключает рассуждение.
            reasoning_effort=True,
            reasoning_levels=REASONING_LEVELS_WITH_NONE,
            file_input=False,
            web_search=False,
            sampling_controls=DEEPSEEK_SAMPLING,
            context_window=1_048_576,
            long_context_threshold=128_000,
            context_budget=400_000,
        ),
    ),
    "anthropic/claude-haiku-5.5": ModelInfo(
        id="anthropic/claude-haiku-5.5",
        title="Claude Haiku 5.5",
        description="Быстрая и дешёвая. Простые вопросы, черновики, сводки.",
        tier="fast",
        capabilities=_caps(
            # probe 2026-12-18: растёт текст рассуждения (low≈high, max заметно
            # больше); endpoints при этом показывали 0/5 — метаданным не верим.
            reasoning_effort=True,
            context_window=1_000_000,
            long_context_threshold=100_000,
            context_budget=80_000,
        ),
    ),
    "openai/gpt-6-luna": ModelInfo(
        id="openai/gpt-6-luna",
        title="GPT-6 Luna",
        description="Цена как у Haiku, но реальный reasoning и полный toolset.",
        tier="fast",
        capabilities=_caps(
            # probe 2026-12-18: токены рассуждения растут, none даёт ~5 токенов
            # ответа, мусорный уровень отклоняется (endpoints показывали 0/4).
            reasoning_effort=True,
            reasoning_levels=REASONING_LEVELS_WITH_NONE,
            context_window=1_050_000,
            long_context_threshold=272_000,
            context_budget=250_000,
        ),
    ),
    # --- ⚖️ balanced ---
    "anthropic/claude-sonnet-5.5": ModelInfo(
        id="anthropic/claude-sonnet-5.5",
        title="Claude Sonnet 5.5",
        description="Баланс скорости и качества. Большинство задач.",
        tier="balanced",
        capabilities=_caps(
            # probe 2026-12-18: рассуждение включается только на max
            # (low/high — без текста рассуждения). endpoints показывали 0/5.
            reasoning_effort=True,
            context_window=1_000_000,
            context_budget=400_000,
        ),
    ),
    "openai/gpt-6.2-sol": ModelInfo(
        id="openai/gpt-6.2-sol",
        title="GPT-6.2 Sol",
        description="Топовая OpenAI. Дорогая, полный toolset.",
        tier="balanced",
        capabilities=_caps(
            reasoning_effort=True,
            context_window=1_050_000,
            long_context_threshold=272_000,
            context_budget=250_000,
        ),
    ),
    "google/gemini-4-hydrogen": ModelInfo(
        id="google/gemini-4-hydrogen",
        title="Gemini 4 Hydrogen",
        description="Быстрая и универсальная модель Google.",
        tier="balanced",
        capabilities=_caps(
            # probe 2026-12-18: уровни не меняют ни токены, ни время; none
            # не отключает рассуждение. Параметр не отправляем и не показываем.
            reasoning_effort=False,
            context_window=1_048_576,
            context_budget=200_000,
        ),
    ),
    "google/gemini-4-neon": ModelInfo(
        id="google/gemini-4-neon",
        title="Gemini 4 Neon",
        description="Мощная модель Google для сложных задач.",
        tier="balanced",
        capabilities=_caps(
            # probe 2026-12-18: как у Hydrogen — уровни не применяются.
            reasoning_effort=False,
            context_window=1_048_576,
            context_budget=200_000,
        ),
    ),
    # --- 💎 premium ---
    "anthropic/claude-opus-5.5": ModelInfo(
        id="anthropic/claude-opus-5.5",
        title="Claude Opus 5.5",
        description="Максимальное качество. Сложный анализ и код.",
        tier="premium",
        capabilities=_caps(
            # probe 2026-12-18: текст рассуждения растёт с уровнем (max ≈ 2x low);
            # endpoints показывали 0/6.
            reasoning_effort=True,
            context_window=1_000_000,
            context_budget=400_000,
        ),
    ),
    "anthropic/claude-fable-5.2": ModelInfo(
        id="anthropic/claude-fable-5.2",
        title="Claude Fable 5.2",
        description="Флагман Anthropic. Максимальная глубина анализа.",
        tier="premium",
        capabilities=_caps(
            reasoning_effort=True,
            context_window=1_000_000,
            context_budget=400_000,
        ),
    ),
}

MODEL_IDS: tuple[str, ...] = tuple(MODELS)
LEGACY_MODEL_IDS: dict[str, str] = {
    "openai/gpt-6-luna-pro": "openai/gpt-6-luna",
    "openai/gpt-6.1-terra-pro": "openai/gpt-6.1-terra",
    "openai/gpt-6.1-sol-pro": "openai/gpt-6.1-sol",
}
TIERS: tuple[str, ...] = ("fast", "balanced", "premium")
TIER_TITLES: dict[str, str] = {
    "fast": "🚀 Быстрые",
    "balanced": "⚖️ Сбалансированные",
    "premium": "💎 Мощные",
}


def reasoning_levels_for(model_id: str) -> tuple[str, ...]:
    """Уровни reasoning_effort, которые модель реально применяет, иначе ().

    Единственный источник для веб-API и меню Telegram: раньше веб читал
    отдельный словарь, и два интерфейса расходились.
    """
    model = get_model(model_id)
    if model is None or not model.capabilities.reasoning_grading:
        return ()
    return model.capabilities.reasoning_levels


def canonical_model_id(model_id: str) -> str:
    """Вернуть актуальный ID модели для сохранённых legacy-настроек."""
    return LEGACY_MODEL_IDS.get(model_id, model_id)


def get_model(model_id: str) -> ModelInfo | None:
    return MODELS.get(canonical_model_id(model_id))


def model_index(model_id: str) -> int | None:
    try:
        return list(MODELS).index(canonical_model_id(model_id))
    except ValueError:
        return None
