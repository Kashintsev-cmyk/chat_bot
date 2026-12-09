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
# RouterAI exposes a separate 1h cache-write price for Claude.
_CACHE_MARKER = {"type": "ephemeral", "ttl": "1h"}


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
    web_search: bool = False,
    web_search_engine: str = "exa",
    web_search_max_results: int = 5,
    reasoning_effort_override: bool = False,
    **extra: Any,
) -> dict[str, Any]:
    """Параметры chat.completions.create, отфильтрованные по capabilities.

    - `max_tokens` клампится к `caps.max_output_tokens`.
    - `reasoning_effort` уходит только если валиден для модели.
    - sampling (temperature/top_p/...) — только если в `caps.sampling_controls`.
    - tools/tool_choice — только если `caps.tools`.
    - response_format — только если `caps.structured_outputs`.
    - `web_search` — встроенный поиск RouterAI, только если `caps.web_search`.
      Передаётся через `extra_body`: `plugins` — расширение RouterAI, которого
      нет в сигнатуре `AsyncCompletions.create`. В top-level kwargs SDK падает
      с `TypeError: unexpected keyword argument 'plugins'`.
    """
    caps = model_info.capabilities
    # max_tokens == 0 — «максимум модели»: подставляем потолок из capabilities.
    effective_max = max_tokens if max_tokens > 0 else caps.max_output_tokens
    kwargs: dict[str, Any] = {
        "model": model_info.id,
        "messages": list(messages),
        "max_tokens": min(effective_max, caps.max_output_tokens),
    }
    # Гейт по caps.reasoning_effort, а не по caps.reasoning: /models отдаёт
    # АГРЕГАТ supported_parameters по всем провайдерам, и он обещает параметр,
    # которого нет ни у одного endpoint (у Claude 5.5 и GPT-6* — 0/N).
    # RouterAI такой параметр молча игнорирует (probe 2026-11-21), поэтому
    # отправлять его бессмысленно.
    valid_effort = (
        caps.reasoning_effort
        and reasoning_effort in caps.reasoning_levels
        and caps.reasoning
    )
    web_effort = reasoning_effort_override and reasoning_effort in {
        "none",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    }
    if valid_effort or web_effort:
        kwargs["reasoning_effort"] = reasoning_effort
    if caps.verbosity and verbosity in caps.verbosity_levels:
        kwargs["verbosity"] = verbosity
    if web_search and caps.web_search:
        kwargs["extra_body"] = {
            "plugins": [
                {
                    "id": "web",
                    "engine": web_search_engine,
                    "max_results": web_search_max_results,
                }
            ]
        }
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
    # B7: фактический провайдер ответа (top-level provider), "" если не отдал.
    provider: str = ""
    response_id: str = ""
    finish_reason: str = ""
    # Источники встроенного web search: [{"url": ..., "title": ...}].
    # RouterAI присылает их в choices[0].message.annotations (type=url_citation).
    sources: tuple[dict[str, str], ...] = ()
    # Нормализованные function tool calls из ответа модели.
    tool_calls: tuple[dict[str, Any], ...] = ()
    # Текст рассуждений модели (chain-of-thought). В SDK такого поля нет:
    # RouterAI кладёт его в message.model_extra["reasoning"] (probe 2026-11-22:
    # deepseek-v4.1-flash с reasoning_effort=high вернул «We need answer one
    # number. 17*23=391…»). Пусто, если провайдер рассуждения не отдал.
    reasoning: str = ""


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


def _extract_sources(response: Any) -> tuple[dict[str, str], ...]:
    """Источники встроенного web search из ``choices[0].message.annotations``.

    RouterAI возвращает список объектов ``Annotation`` (pydantic), у каждого
    ``type == "url_citation"`` и поля ``url_citation.url`` / ``.title``.
    Через ``.model_dump()`` это превращается в обычный dict.

    Источники — приятный бонус: провайдер может их не прислать (или сменить
    схему), и это не должно ломать ответ. Поэтому все обращения защищены.
    """
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ()
    message = getattr(choices[0], "message", None)
    if message is None:
        return ()
    annotations = getattr(message, "annotations", None)
    if not annotations:
        dump = getattr(message, "model_dump", None)
        if callable(dump):
            try:
                annotations = dump().get("annotations")
            except Exception:  # pragma: no cover — защита от чужой схемы
                annotations = None
    if not annotations:
        return ()
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in annotations:
        if not isinstance(item, dict):
            dump = getattr(item, "model_dump", None)
            item = dump() if callable(dump) else None
        if not isinstance(item, dict) or item.get("type") != "url_citation":
            continue
        citation = item.get("url_citation") or {}
        url = citation.get("url")
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({"url": str(url), "title": str(citation.get("title") or url)})
    return tuple(out)


def _extract_provider(response: Any) -> str:
    """Фактический провайдер ответа (B7).

    RouterAI кладёт его в ТЕЛО ответа рядом с choices/usage:
    "provider":"BytePlus" (живой probe 2026-11-22). OpenAI-совместимый SDK
    может убрать поле в model_extra, а у endpoints то же поле называется
    provider_name, поэтому перебираем все варианты.

    Пустая строка, если провайдер не отдал: тогда цена считается по /models.
    """
    names = ("provider", "provider_name")
    for key in names:
        value = getattr(response, key, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    extra = getattr(response, "model_extra", None)
    if isinstance(extra, dict):
        for key in names:
            value = extra.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _extract_reasoning(response: Any) -> str:
    """Текст рассуждений модели (chain-of-thought) из ответа RouterAI.

    В SDK `ChatCompletionMessage` такого поля нет — RouterAI кладёт его в
    `model_extra["reasoning"]`. Живой probe 2026-11-22 (deepseek-v4.1-flash,
    reasoning_effort=high) вернул именно там: «We need answer one number.
    17*23=391…». Пробуем также `reasoning_content` — так поле называют
    OpenAI-совместимые прокси вроде vLLM, и это ничего не стоит.

    Пустая строка, если провайдер рассуждения не отдал: у Claude через
    RouterAI поле отсутствует, и это нормальный режим, а не ошибка.
    """
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ""
    message = getattr(choices[0], "message", None)
    if message is None:
        return ""
    extra = getattr(message, "model_extra", None) or {}
    for key in ("reasoning", "reasoning_content"):
        value = extra.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _extract_tool_calls(response: Any) -> tuple[dict[str, Any], ...]:
    """Нормализовать function tool calls для общего цикла исполнения."""
    choices = getattr(response, "choices", None) or []
    if not choices:
        return ()
    message = getattr(choices[0], "message", None)
    raw_calls = getattr(message, "tool_calls", None) or []
    result: list[dict[str, Any]] = []
    for call in raw_calls:
        if isinstance(call, dict):
            call_id = call.get("id")
            function = call.get("function") or {}
        else:
            call_id = getattr(call, "id", None)
            function = getattr(call, "function", None)
        if isinstance(function, dict):
            name = function.get("name")
            arguments = function.get("arguments", "{}")
        else:
            name = getattr(function, "name", None)
            arguments = getattr(function, "arguments", "{}")
        if not isinstance(call_id, str) or not isinstance(name, str):
            continue
        if not isinstance(arguments, str):
            arguments = str(arguments)
        result.append(
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": arguments},
            }
        )
    return tuple(result)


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
        web_search: bool = False,
        web_search_engine: str = "exa",
        web_search_max_results: int = 5,
        reasoning_effort_override: bool = False,
        **extra: Any,
    ) -> Completion:
        """Отправить сообщения в модель и вернуть текст, usage и cost.

        `model` — `ModelInfo` (предпочтительно) или str id (backward-compat).
        `extra` — sampling/tools/tool_choice/response_format/stop; фильтруются
        по capabilities, лишние молча отбрасываются.
        `session_id` — ключ sticky-роутинга провайдера: с ним последующие
        запросы диалога идут к тому же провайдеру, который держит наш
        префиксный кэш. Без него кэш промахивается при смене провайдера.
        `web_search` — встроенный поиск RouterAI (plugins через extra_body).
        Игнорируется, если модель его не поддерживает (`caps.web_search`).
        """
        info: ModelInfo | None
        if isinstance(model, ModelInfo):
            info = model
        else:
            # Использовать свежие capabilities из API-каталога, если они есть;
            # при недоступности API сохранить статический fallback.
            from chat_bot.model_catalog import catalog

            info = catalog.get(model) or get_model(model)
        if info is None:
            raise LLMError(f"Unknown model: {model}", retryable=False)
        kwargs = build_request_kwargs(
            info,
            messages,
            max_tokens,
            reasoning_effort,
            verbosity,
            web_search=web_search,
            web_search_engine=web_search_engine,
            web_search_max_results=web_search_max_results,
            reasoning_effort_override=reasoning_effort_override,
            **extra,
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
        choice = choices[0]
        message = getattr(choice, "message", None)
        content = getattr(message, "content", None) or ""
        reasoning = _extract_reasoning(response)
        tool_calls = getattr(message, "tool_calls", None) or []
        finish_reason = str(getattr(choice, "finish_reason", None) or "")
        response_id = str(getattr(response, "id", None) or "")
        (
            input_tokens,
            output_tokens,
            reasoning_tokens,
            cache_read_tokens,
            cache_write_tokens,
            cost,
        ) = _read_usage(response)
        if not content.strip():
            logger.warning(
                "empty LLM content: model=%s provider=%s response_id=%s "
                "finish_reason=%s in=%d out=%d reasoning_tokens=%d "
                "reasoning_chars=%d tool_calls=%d cost=%s",
                info.id,
                _extract_provider(response) or "unknown",
                response_id or "unknown",
                finish_reason or "unknown",
                input_tokens,
                output_tokens,
                reasoning_tokens,
                len(reasoning),
                len(tool_calls),
                cost,
            )
        return Completion(
            text=content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            cost=cost,
            sources=_extract_sources(response) if web_search else (),
            reasoning=reasoning,
            provider=_extract_provider(response),
            response_id=response_id,
            finish_reason=finish_reason,
            tool_calls=_extract_tool_calls(response),
        )

    async def upload_file(self, filename: str, data: bytes, mime_type: str) -> str:
        """Загрузить документ в RouterAI Files API и вернуть временный file id."""
        result = await self._client.files.create(
            file=(filename, data, mime_type),
            purpose="user_data",
            expires_after={"anchor": "created_at", "seconds": 86_400},
        )
        return result.id

    async def delete_file(self, file_id: str) -> None:
        """Удалить временный документ из RouterAI Files API."""
        await self._client.files.delete(file_id)

    async def close(self) -> None:
        await self._client.close()
