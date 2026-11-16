"""Каталог моделей (RouterAI) и их возможности."""

from __future__ import annotations

from dataclasses import dataclass

# Уровни reasoning для Claude 5.5 (chat completions, поле reasoning_effort).
CLAUDE_REASONING_LEVELS: tuple[str, ...] = ("none", "low", "medium", "high", "max")
REASONING_OFF = "none"


@dataclass(frozen=True)
class ModelCapabilities:
    # Допустимые значения reasoning_effort. temperature/top_p не используем:
    # Claude 4.7+ отвергает их (не-дефолтное значение = 400).
    reasoning_levels: tuple[str, ...]


@dataclass(frozen=True)
class ModelInfo:
    id: str
    title: str
    description: str
    capabilities: ModelCapabilities


_CLAUDE_CAPS = ModelCapabilities(reasoning_levels=CLAUDE_REASONING_LEVELS)

# Порядок = порядок кнопок в меню моделей.
MODELS: tuple[ModelInfo, ...] = (
    ModelInfo(
        id="anthropic/claude-haiku-5.5",
        title="Claude Haiku 5.5",
        description="Быстрая и дешёвая. Простые вопросы, черновики, сводки.",
        capabilities=_CLAUDE_CAPS,
    ),
    ModelInfo(
        id="anthropic/claude-sonnet-5.5",
        title="Claude Sonnet 5.5",
        description="Баланс скорости и качества. Подходит для большинства задач.",
        capabilities=_CLAUDE_CAPS,
    ),
    ModelInfo(
        id="anthropic/claude-opus-5.5",
        title="Claude Opus 5.5",
        description="Максимальное качество. Сложный анализ и код, медленнее и дороже.",
        capabilities=_CLAUDE_CAPS,
    ),
)

MODEL_IDS: tuple[str, ...] = tuple(m.id for m in MODELS)


def get_model(model_id: str) -> ModelInfo | None:
    """Описание модели по id или None, если её нет в каталоге."""
    for model in MODELS:
        if model.id == model_id:
            return model
    return None


def model_index(model_id: str) -> int | None:
    """Позиция модели в каталоге (нужна для коротких callback_data)."""
    for idx, model in enumerate(MODELS):
        if model.id == model_id:
            return idx
    return None
