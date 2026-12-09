"""PTL-retry на main LLM call: drop 20% старых раундов и повтор.

Отличие от compression.compress():
- compress() защищает САМ СУММАРИЗАТОР от переполнения (он сжимает, но
  сам может упереться в свой контекст).
- complete_with_ptl_retry() защищает ОСНОВНОЙ запрос, когда history уже
  не влезает в контекст выбранной модели (например, Opus 5.5 + 1M ctx,
  но история распухла или модель переключили на Haiku с меньшим ctx).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from chat_bot.compression import (
    PTL_MAX_RETRIES,
    CompressionState,
    build_context,
    drop_oldest_rounds,
)
from chat_bot.llm import Completion, ContextLengthError, LLMClient, LLMError
from chat_bot.messages import Message

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 4


async def complete_with_ptl_retry(
    llm: LLMClient,
    *,
    model: str,
    history: list[Message],
    compression_state: CompressionState,
    system: str,
    max_tokens: int,
    reasoning_effort: str,
    verbosity: str = "",
    max_retries: int = PTL_MAX_RETRIES,
    session_id: str = "",
    web_search: bool = False,
    web_search_engine: str = "exa",
    web_search_max_results: int = 5,
    reasoning_effort_override: bool = False,
    tools: list[dict[str, Any]] | None = None,
    tool_handler: Callable[[str, dict[str, Any]], str] | None = None,
    trace: Callable[[dict[str, Any]], None] | None = None,
    **extra: object,
) -> tuple[Completion, list[Message]]:
    """Вызвать llm.complete, при ContextLengthError — дропнуть старые раунды.

    Возвращает (completion, актуальная_история). История может быть урезана
    (см. drop_oldest_rounds). При исчерпании max_retries — raise
    ContextLengthError наружу: caller решает, что показать пользователю.
    """
    for attempt in range(max_retries + 1):
        payload = build_context(compression_state, history, system)
        try:
            working_payload = list(payload)
            totals = {
                "input_tokens": 0,
                "output_tokens": 0,
                "reasoning_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
            }
            known_cost = 0.0
            has_cost = False
            executed_tool = False

            for tool_round in range(MAX_TOOL_ROUNDS + 1):
                call_kwargs: dict[str, Any] = {}
                if tools and tool_handler is not None:
                    call_kwargs.update(tools=tools, tool_choice="auto")

                completion = await llm.complete(
                    model=model,
                    messages=working_payload,
                    max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort,
                    verbosity=verbosity,
                    session_id=session_id,
                    web_search=web_search,
                    web_search_engine=web_search_engine,
                    web_search_max_results=web_search_max_results,
                    reasoning_effort_override=reasoning_effort_override,
                    **call_kwargs,
                    **extra,
                )
                for field in totals:
                    totals[field] += getattr(completion, field)
                if trace is not None:
                    trace(
                        {
                            "type": "llm",
                            "model": model,
                            "input_tokens": completion.input_tokens,
                            "output_tokens": completion.output_tokens,
                            "cache_read_tokens": completion.cache_read_tokens,
                            "cache_write_tokens": completion.cache_write_tokens,
                            "reasoning_tokens": completion.reasoning_tokens,
                            "cost": completion.cost,
                            "finish_reason": completion.finish_reason,
                            "tool_names": [
                                function.get("name")
                                for call in completion.tool_calls
                                if isinstance((function := call.get("function")), dict)
                                and isinstance(function.get("name"), str)
                            ],
                        }
                    )
                if completion.cost is not None:
                    known_cost += completion.cost
                    has_cost = True

                if not completion.tool_calls:
                    if not executed_tool:
                        return completion, history
                    return (
                        replace(
                            completion,
                            input_tokens=totals["input_tokens"],
                            output_tokens=totals["output_tokens"],
                            reasoning_tokens=totals["reasoning_tokens"],
                            cache_read_tokens=totals["cache_read_tokens"],
                            cache_write_tokens=totals["cache_write_tokens"],
                            cost=known_cost if has_cost else None,
                        ),
                        history,
                    )

                if not tools or tool_handler is None:
                    raise LLMError(
                        "Модель запросила инструмент, который недоступен.",
                        retryable=False,
                    )
                if tool_round == MAX_TOOL_ROUNDS:
                    raise LLMError(
                        "Превышен лимит последовательных вызовов инструментов.",
                        retryable=False,
                    )

                executed_tool = True
                working_payload.append(
                    {
                        "role": "assistant",
                        "content": completion.text or None,
                        "tool_calls": list(completion.tool_calls),
                    }
                )
                for call in completion.tool_calls:
                    function = call.get("function")
                    if not isinstance(function, dict):
                        continue
                    name = function.get("name")
                    raw_arguments = function.get("arguments", "{}")
                    call_id = call.get("id")
                    if not isinstance(name, str) or not isinstance(call_id, str):
                        continue
                    try:
                        arguments = json.loads(raw_arguments)
                        if not isinstance(arguments, dict):
                            raise ValueError(
                                "Аргументы инструмента должны быть объектом."
                            )
                        result = tool_handler(name, arguments)
                        tool_status = "ok"
                    except (json.JSONDecodeError, ValueError) as exc:
                        result = f"Ошибка инструмента: {exc}"
                        tool_status = "error"
                    except Exception:
                        logger.exception("tool handler failed: %s", name)
                        result = "Ошибка инструмента."
                        tool_status = "error"
                    if trace is not None:
                        trace(
                            {
                                "type": "tool",
                                "name": name,
                                "status": tool_status,
                                "result_chars": len(result),
                            }
                        )
                    working_payload.append(
                        {
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": result,
                        }
                    )
        except ContextLengthError:
            if attempt == max_retries:
                raise
            dropped = drop_oldest_rounds(history)
            # не дропаем ниже 1 раунда (2 сообщения) и требуем прогресс
            if len(dropped) < 2 or len(dropped) >= len(history):
                raise
            logger.warning(
                "main PTL retry %d/%d: history %d→%d",
                attempt + 1,
                max_retries,
                len(history),
                len(dropped),
            )
            history = dropped
    raise RuntimeError("unreachable: for-loop should return or raise")
