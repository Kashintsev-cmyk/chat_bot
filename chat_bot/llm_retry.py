"""PTL-retry на main LLM call: drop 20% старых раундов и повтор.

Отличие от compression.compress():
- compress() защищает САМ СУММАРИЗАТОР от переполнения (он сжимает, но
  сам может упереться в свой контекст).
- complete_with_ptl_retry() защищает ОСНОВНОЙ запрос, когда history уже
  не влезает в контекст выбранной модели (например, Opus 5.5 + 1M ctx,
  но история распухла или модель переключили на Haiku с меньшим ctx).
"""

from __future__ import annotations

import logging

from chat_bot.compression import (
    PTL_MAX_RETRIES,
    CompressionState,
    build_context,
    drop_oldest_rounds,
)
from chat_bot.llm import Completion, ContextLengthError, LLMClient
from chat_bot.messages import Message

logger = logging.getLogger(__name__)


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
            completion = await llm.complete(
                model=model,
                messages=payload,
                max_tokens=max_tokens,
                reasoning_effort=reasoning_effort,
                verbosity=verbosity,
                session_id=session_id,
                web_search=web_search,
                web_search_engine=web_search_engine,
                web_search_max_results=web_search_max_results,
                **extra,
            )
            return completion, history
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
