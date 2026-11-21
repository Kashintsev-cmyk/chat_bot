"""Клиент LLM поверх RouterAI (OpenAI-совместимый API)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, cast

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
)
from openai.types.chat import ChatCompletionMessageParam

from chat_bot.models import ModelInfo, get_model

logger = logging.getLogger(__name__)

# Маркеры ошибки переполнения контекста у провайдеров (400 Bad Request).
_CONTEXT_LENGTH_MARKERS = (
    "context length",
    "context_length",
    "maximum context",
    "prompt is too long",
    "too many tokens",
)

# Точка префиксного кэша Anthropic. Порт _apply_cache_anchor из
# agent-coder/agent_coder/llm/client.py.
_CACHE_MARKER = {"type": "ephemeral"}


def apply_cache_anchor(
    messages: Sequence[dict[str, Any]],
    stable_count: int | None = None,
) -> list[dict[str, Any]]:
    """Поставить cache_control на последнее СТАБИЛЬНОЕ сообщение.

    Live-probe RouterAI 2026-11-21 (Haiku 5.5, 4 хода): top-level
    `extra_body.cache_control` и якорь на сообщении дают ОДИНАКОВЫЙ кэш —
    100% попаданий начиная со второго хода (in=7742, cached=7722; хвост
    запроса RouterAI из кэша корректно исключает). То есть top-level через
    RouterAI работает, а прежнее объяснение «top-level ставит точку в конец
    запроса и потому промахивается» — неверно.

    Якорь на сообщении всё равно оставлен: он детерминирован и не зависит от
    того, как прокси трактует top-level поле, а при появлении tools-блоков
    перед messages точка кэша остаётся на конце стабильного префикса (у
    Anthropic кэш покрывает префикс tools→system→messages).

    Breakpoint в `content` последнего стабильного сообщения даёт попадание
    на всём стабильном префиксе, а хвост после него кэш не ломает.

    `stable_count` — сколько ведущих сообщений стабильны (история сессии без
    волатильного хвоста). None — считаем стабильным всё.

    Возвращает НОВЫЙ список: исходные сообщения не мутируются, иначе точка
    кэша осела бы в истории сессии и попала в storage.
    """
    if not messages:
        return list(messages)
    end = len(messages) if stable_count is None else min(stable_count, len(messages))
    if end <= 0:
        return list(messages)

    # Ближайшее к концу стабильной части сообщение с непустым content:
    # у assistant с tool_calls content=None, у него кэшировать нечего.
    idx = None
    for i in range(end - 1, -1, -1):
        if messages[i].get("content"):
            idx = i
            break
    if idx is None:
        return list(messages)

    anchor = dict(messages[idx])
    content = anchor["content"]

    if isinstance(content, str):
        anchor["content"] = [
            {"type": "text", "text": content, "cache_control": _CACHE_MARKER}
        ]
    elif isinstance(content, list) and content:
        blocks = [dict(b) if isinstance(b, dict) else b for b in content]
        for block in reversed(blocks):
            if isinstance(block, dict) and block.get("type") == "text":
                block["cache_control"] = _CACHE_MARKER
                break
        else:
            if isinstance(blocks[-1], dict):
                blocks[-1]["cache_control"] = _CACHE_MARKER
        anchor["content"] = blocks
    else:
        return list(messages)

    out = list(messages)
    out[idx] = anchor
    return out


def stable_prefix_len(messages: Sequence[dict[str, Any]]) -> int | None:
    """Длина стабильной части запроса для якоря кэша.

    Стабильно всё, кроме последнего сообщения, если это новый вопрос
    пользователя: он уникален в каждом ходе и кэшировать его бессмысленно.
    Ответ ассистента и более ранняя история — стабильны.

    None (кэшируем всё) — когда хвост не user: например [system] на первом
    запросе сессии или сообщение ассистента при повторном вызове.
    """
    if not messages:
        return None
    if messages[-1].get("role") == "user":
        return len(messages) - 1
    return None


# Sampling-параметры, которые могут быть переданы в build_request_kwargs.
_SAMPLING_PARAMS = (
    "temperature",
    "top_p",
    "top_k",
    "frequency_penalty",
    "presence_penalty",
    "repetition_penalty",
    "min_p",
    "logit_bias",
)


class LLMError(Exception):
    """Ошибка запроса к модели."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class ContextLengthError(LLMError):
    """Промпт не помещается в контекст модели.

    Не retryable на уровне LLM-клиента: повтор с тем же промптом упадёт так же.
    PTL-retry (drop 20% и повтор) — уровень компрессии (P1).
    """


def is_context_length_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _CONTEXT_LENGTH_MARKERS)


def build_request_kwargs(
    model_info: ModelInfo,
    messages: Sequence[dict[str, Any]],
    max_tokens: int,
    reasoning_effort: str = "",
    verbosity: str = "",
    **extra: Any,
) -> dict[str, Any]:
    """Параметры chat.completions.create, отфильтрованные по capabilities.

    - `max_tokens` клампится к `caps.max_output_tokens`.
    - `reasoning_effort` уходит только если валиден для модели.
    - sampling (temperature/top_p/...) — только если в `caps.sampling_controls`.
    - tools/tool_choice — только если `caps.tools`.
    - response_format — только если `caps.structured_outputs`.
    """
    caps = model_info.capabilities
    kwargs: dict[str, Any] = {
        "model": model_info.id,
        "messages": list(messages),
        "max_tokens": min(max_tokens, caps.max_output_tokens),
    }
    # Гейт по caps.reasoning_effort, а не по caps.reasoning: /models отдаёт
    # АГРЕГАТ supported_parameters по всем провайдерам, и он обещает параметр,
    # которого нет ни у одного endpoint (у Claude 5.5 и GPT-6* — 0/N).
    # RouterAI такой параметр молча игнорирует (probe 2026-11-21), поэтому
    # отправлять его бессмысленно.
    if (
        caps.reasoning_effort
        and reasoning_effort in caps.reasoning_levels
        and caps.reasoning
    ):
        kwargs["reasoning_effort"] = reasoning_effort
    if caps.verbosity and verbosity in caps.verbosity_levels:
        kwargs["verbosity"] = verbosity
    for key in _SAMPLING_PARAMS:
        if key in extra and key in caps.sampling_controls:
            kwargs[key] = extra[key]
    if caps.tools:
        for key in ("tools", "tool_choice"):
            if key in extra:
                kwargs[key] = extra[key]
    if caps.structured_outputs and "response_format" in extra:
        kwargs["response_format"] = extra["response_format"]
    if "stop" in extra:
        kwargs["stop"] = extra["stop"]
    return kwargs


@dataclass(frozen=True)
class Completion:
    """Ответ модели и её usage (cost — ₽ из RouterAI, None если не пришёл)."""

    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    # Запись в префиксный кэш: RouterAI кладёт её в тот же
    # prompt_tokens_details, что и cached_tokens (probe 2026-11-16). Первый
    # запрос диалога даёт cache_write>0 и cached=0, второй — наоборот.
    # Метрика нужна, чтобы видеть, прогрет ли префикс (см. agent-coder
    # llm/types.py:Usage.cache_write_tokens).
    cache_write_tokens: int = 0
    cost: float | None = None


def _response_error(response: Any) -> str | None:
    """Текст ошибки, если провайдер вернул её в теле ответа с кодом 200.

    RouterAI (как прокси) умеет отдать HTTP 200 и `{"error": {...}}` без
    `choices`. Без этой проверки падаем на `choices[0]` с TypeError, и
    настоящая причина теряется.
    """
    error = getattr(response, "error", None)
    if error is None:
        extra = getattr(response, "model_extra", None) or {}
        error = extra.get("error")
    if not error:
        return None
    if isinstance(error, dict):
        message = error.get("message") or error.get("code")
        provider = (error.get("metadata") or {}).get("provider_name")
        text = str(message or "unknown error")
        return f"{provider}: {text}" if provider else text
    return str(error)


def _read_usage(response: Any) -> tuple[int, int, int, int, int, float | None]:
    """Токены и cost из ответа RouterAI.

    Возвращает (input, output, reasoning, cache_read, cache_write, cost).
    cache_read — prompt_tokens_details.cached_tokens (OpenAI-совместимое),
    cache_write — cache_write_tokens оттуда же (RouterAI-специфичное поле).
    """
    raw = getattr(response, "usage", None)
    if raw is None:
        return 0, 0, 0, 0, 0, None
    input_tokens = getattr(raw, "prompt_tokens", None) or 0
    output_tokens = getattr(raw, "completion_tokens", None) or 0
    completion_details = getattr(raw, "completion_tokens_details", None)
    reasoning_tokens = (
        (getattr(completion_details, "reasoning_tokens", 0) or 0)
        if completion_details
        else 0
    )
    prompt_details = getattr(raw, "prompt_tokens_details", None)
    cache_read = (
        (getattr(prompt_details, "cached_tokens", 0) or 0) if prompt_details else 0
    )
    cache_write = (
        (getattr(prompt_details, "cache_write_tokens", 0) or 0) if prompt_details else 0
    )
    cost: float | None = None
    direct = getattr(raw, "cost", None)
    if isinstance(direct, (int, float)):
        cost = float(direct)
    else:
        extra = getattr(raw, "model_extra", None) or {}
        val = extra.get("cost")
        if isinstance(val, (int, float)):
            cost = float(val)
    return (
        int(input_tokens),
        int(output_tokens),
        int(reasoning_tokens),
        int(cache_read),
        int(cache_write),
        cost,
    )


async def _with_retry(
    fn: Callable[[], Awaitable[Any]],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
) -> Any:
    """Экспоненциальный backoff для retryable LLMError.

    Паттерн портирован из agent_coder/agent/loop.py:308-322.
    Retry только при `exc.retryable=True` (429/timeout/5xx). 4xx — сразу raise.
    """
    attempt = 0
    while True:
        try:
            return await fn()
        except LLMError as exc:
            attempt += 1
            if not exc.retryable or attempt >= max_attempts:
                raise
            delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
            logger.warning(
                "LLM retry %d/%d in %.2fs: %s",
                attempt,
                max_attempts - 1,
                delay,
                type(exc).__name__,
            )
            await asyncio.sleep(delay)


class LLMClient:
    def __init__(self, api_key: str, base_url: str) -> None:
        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url)

    async def complete(
        self,
        model: str | ModelInfo,
        messages: Sequence[dict[str, Any]],
        max_tokens: int,
        reasoning_effort: str = "",
        verbosity: str = "",
        session_id: str = "",
        **extra: Any,
    ) -> Completion:
        """Отправить сообщения в модель и вернуть текст, usage и cost.

        `model` — `ModelInfo` (предпочтительно) или str id (backward-compat).
        `extra` — sampling/tools/tool_choice/response_format/stop; фильтруются
        по capabilities, лишние молча отбрасываются.
        `session_id` — ключ sticky-роутинга провайдера: с ним последующие
        запросы диалога идут к тому же провайдеру, который держит наш
        префиксный кэш. Без него кэш промахивается при смене провайдера.
        """
        info = model if isinstance(model, ModelInfo) else get_model(model)
        if info is None:
            raise LLMError(f"Unknown model: {model}", retryable=False)
        kwargs = build_request_kwargs(
            info, messages, max_tokens, reasoning_effort, verbosity, **extra
        )
        # Anthropic кэширует только с явным cache_control, а top-level флаг
        # ставит точку в конец запроса (на свежий вопрос) — попаданий ноль.
        # Ставим breakpoint в content последнего стабильного сообщения.
        if info.id.startswith("anthropic/"):
            anchored = apply_cache_anchor(
                kwargs["messages"], stable_prefix_len(kwargs["messages"])
            )
            kwargs["messages"] = anchored
        typed = cast(list[ChatCompletionMessageParam], kwargs.pop("messages"))

        headers: dict[str, str] = {}
        if session_id:
            headers["x-session-id"] = session_id

        async def _call() -> Any:
            try:
                return await self._client.chat.completions.create(
                    messages=typed, extra_headers=headers or None, **kwargs
                )
            except BadRequestError as exc:
                if is_context_length_error(exc):
                    raise ContextLengthError(str(exc), retryable=False) from exc
                raise LLMError(str(exc), retryable=False) from exc
            except RateLimitError as exc:
                raise LLMError(str(exc), retryable=True) from exc
            except AuthenticationError as exc:
                raise LLMError(str(exc), retryable=False) from exc
            except PermissionDeniedError as exc:
                raise LLMError(str(exc), retryable=False) from exc
            except NotFoundError as exc:
                raise LLMError(str(exc), retryable=False) from exc
            except InternalServerError as exc:
                raise LLMError(str(exc), retryable=True) from exc
            except APIStatusError as exc:
                raise LLMError(str(exc), retryable=exc.status_code >= 500) from exc
            except APITimeoutError as exc:
                raise LLMError(str(exc), retryable=True) from exc
            except APIConnectionError as exc:
                raise LLMError(str(exc), retryable=True) from exc
            except Exception as exc:
                logger.warning("LLM request failed: %s", type(exc).__name__)
                raise LLMError(str(exc), retryable=False) from exc

        response = await _with_retry(_call)
        error = _response_error(response)
        if error is not None:
            # Тело с ошибкой вместо ответа: причина видна, retry не поможет.
            logger.warning("провайдер вернул ошибку в теле ответа: %s", error)
            raise LLMError(error, retryable=False)
        choices = getattr(response, "choices", None)
        if not choices:
            raise LLMError("провайдер вернул пустой ответ без choices", retryable=False)
        content = choices[0].message.content or ""
        (
            input_tokens,
            output_tokens,
            reasoning_tokens,
            cache_read_tokens,
            cache_write_tokens,
            cost,
        ) = _read_usage(response)
        return Completion(
            text=content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            cost=cost,
        )

    async def upload_file(self, filename: str, data: bytes, mime_type: str) -> str:
        """Загрузить документ в RouterAI Files API и вернуть временный file id."""
        result = await self._client.files.create(
            file=(filename, data, mime_type),
            purpose="user_data",
        )
        return result.id

    async def delete_file(self, file_id: str) -> None:
        """Удалить временный документ из RouterAI Files API."""
        await self._client.files.delete(file_id)

    async def close(self) -> None:
        await self._client.close()
