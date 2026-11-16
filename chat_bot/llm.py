"""Клиент LLM поверх RouterAI (OpenAI-совместимый API)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from openai import AsyncOpenAI, BadRequestError
from openai.types.chat import ChatCompletionMessageParam

from chat_bot.models import REASONING_OFF

logger = logging.getLogger(__name__)

# Маркеры ошибки переполнения контекста у провайдеров (400 Bad Request).
_CONTEXT_LENGTH_MARKERS = (
    "context length",
    "context_length",
    "maximum context",
    "prompt is too long",
    "too many tokens",
)


class LLMError(Exception):
    """Ошибка запроса к модели."""


class ContextLengthError(LLMError):
    """Промпт не помещается в контекст модели."""


def is_context_length_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _CONTEXT_LENGTH_MARKERS)


def build_request_kwargs(
    model: str,
    messages: Sequence[dict[str, str]],
    max_tokens: int,
    reasoning_effort: str,
) -> dict[str, Any]:
    """Параметры chat.completions.create для Claude 5.5.

    temperature/top_p намеренно не передаются: Claude 4.7+ отвергает их.
    reasoning_effort уходит только если пользователь его включил.
    """
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": list(messages),
        "max_tokens": max_tokens,
    }
    if reasoning_effort and reasoning_effort != REASONING_OFF:
        kwargs["reasoning_effort"] = reasoning_effort
    return kwargs


@dataclass(frozen=True)
class Completion:
    """Ответ модели и её usage (cost — ₽ из RouterAI, None если не пришёл)."""

    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float | None = None


def _read_usage(response: Any) -> tuple[int, int, float | None]:
    """Токены и cost из ответа RouterAI (как в agent-coder/llm/client.py)."""
    raw = getattr(response, "usage", None)
    if raw is None:
        return 0, 0, None
    input_tokens = getattr(raw, "prompt_tokens", None) or 0
    output_tokens = getattr(raw, "completion_tokens", None) or 0
    cost: float | None = None
    direct = getattr(raw, "cost", None)
    if isinstance(direct, (int, float)):
        cost = float(direct)
    else:
        extra = getattr(raw, "model_extra", None) or {}
        val = extra.get("cost")
        if isinstance(val, (int, float)):
            cost = float(val)
    return int(input_tokens), int(output_tokens), cost


class LLMClient:
    def __init__(self, api_key: str, base_url: str) -> None:
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url)

    async def complete(
        self,
        model: str,
        messages: Sequence[dict[str, str]],
        max_tokens: int,
        reasoning_effort: str = REASONING_OFF,
    ) -> Completion:
        """Отправить сообщения в модель и вернуть текст, usage и cost."""
        kwargs = build_request_kwargs(model, messages, max_tokens, reasoning_effort)
        typed = cast(list[ChatCompletionMessageParam], kwargs.pop("messages"))
        try:
            response = await self._client.chat.completions.create(
                messages=typed, **kwargs
            )
        except BadRequestError as exc:
            if is_context_length_error(exc):
                raise ContextLengthError(str(exc)) from exc
            raise LLMError(str(exc)) from exc
        except Exception as exc:
            logger.warning("LLM request failed: %s", type(exc).__name__)
            raise LLMError(str(exc)) from exc
        content = response.choices[0].message.content or ""
        input_tokens, output_tokens, cost = _read_usage(response)
        return Completion(
            text=content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost=cost,
        )

    async def close(self) -> None:
        await self._client.close()
