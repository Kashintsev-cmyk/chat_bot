"""PTL-retry на main LLM call: drop старых, повтор, исчерпание."""

from __future__ import annotations

import pytest

from chat_bot.llm import Completion, ContextLengthError, LLMError
from chat_bot.llm_retry import complete_with_ptl_retry
from chat_bot.messages import Message
from chat_bot.state import CompressionState


def _history(n: int) -> list[Message]:
    return [
        Message(role="user" if i % 2 == 0 else "assistant", content=f"m{i}")
        for i in range(n)
    ]


class _MockLLM:
    """Duck-typed LLMClient: считает вызовы, умеет падать PTL/LLMError."""

    def __init__(
        self, *, fail_ptl: int = 0, fail_other: Exception | None = None
    ) -> None:
        self.calls: list[list[dict[str, str]]] = []
        self._fail_ptl = fail_ptl
        self._fail_other = fail_other

    async def complete(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        reasoning_effort: str,
        verbosity: str = "",
        **extra: object,
    ) -> Completion:
        self.calls.append(messages)
        if self._fail_other is not None:
            raise self._fail_other
        if self._fail_ptl > 0:
            self._fail_ptl -= 1
            raise ContextLengthError("too long", retryable=False)
        return Completion(text="ok")


async def test_ptl_retry_succeeds_after_drop() -> None:
    llm = _MockLLM(fail_ptl=1)
    history = _history(20)
    completion, new_history = await complete_with_ptl_retry(
        llm,  # type: ignore[arg-type]
        model="m",
        history=history,
        compression_state=CompressionState(),
        system="",
        max_tokens=100,
        reasoning_effort="low",
    )
    assert completion.text == "ok"
    assert len(new_history) < len(history)
    assert len(llm.calls) == 2


async def test_ptl_retry_exhausts() -> None:
    llm = _MockLLM(fail_ptl=99)
    with pytest.raises(ContextLengthError):
        await complete_with_ptl_retry(
            llm,  # type: ignore[arg-type]
            model="m",
            history=_history(20),
            compression_state=CompressionState(),
            system="",
            max_tokens=100,
            reasoning_effort="low",
            max_retries=2,
        )


async def test_non_ptl_error_no_retry() -> None:
    llm = _MockLLM(fail_other=LLMError("500", retryable=True))
    with pytest.raises(LLMError):
        await complete_with_ptl_retry(
            llm,  # type: ignore[arg-type]
            model="m",
            history=_history(10),
            compression_state=CompressionState(),
            system="",
            max_tokens=100,
            reasoning_effort="low",
        )
    assert len(llm.calls) == 1


async def test_success_no_history_change() -> None:
    llm = _MockLLM()
    history = _history(10)
    completion, new_history = await complete_with_ptl_retry(
        llm,  # type: ignore[arg-type]
        model="m",
        history=history,
        compression_state=CompressionState(),
        system="",
        max_tokens=100,
        reasoning_effort="low",
    )
    assert completion.text == "ok"
    assert len(new_history) == len(history)
    assert len(llm.calls) == 1


async def test_ptl_retry_too_short_history_raises() -> None:
    """len(history) <= 2 — нечего дропать, raise сразу."""
    llm = _MockLLM(fail_ptl=99)
    with pytest.raises(ContextLengthError):
        await complete_with_ptl_retry(
            llm,  # type: ignore[arg-type]
            model="m",
            history=_history(2),
            compression_state=CompressionState(),
            system="",
            max_tokens=100,
            reasoning_effort="low",
        )
