"""Точка префиксного кэша: cache_control на последнем стабильном сообщении.

Порядок портирован из agent-coder/agent_coder/llm/client.py:_apply_cache_anchor.
Живой замер на chat_bot: top-level `extra_body.cache_control` давал
cache_read=0% на 20+ запросах подряд (Haiku 5.5, до 43K input), поэтому
точка ставится в content конкретного сообщения.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from chat_bot.llm import LLMClient, apply_cache_anchor


def _ok_response() -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="ответ"))],
        usage=SimpleNamespace(prompt_tokens=5, completion_tokens=2),
    )


class _FakeCreate:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls = 0
        self.last_kwargs: dict[str, Any] = {}

    async def create(self, **kwargs: Any) -> Any:
        self.calls += 1
        self.last_kwargs = kwargs
        return self.response


async def _noop() -> None:
    return None


def _client_with(response: Any) -> tuple[LLMClient, _FakeCreate]:
    client = LLMClient(api_key="k", base_url="http://localhost:1")
    fake = _FakeCreate(response)
    client._client = SimpleNamespace(  # type: ignore[assignment]
        chat=SimpleNamespace(completions=fake),
        close=_noop,
    )
    return client, fake


# ---------- apply_cache_anchor: чистая функция ----------

MARKER = {"type": "ephemeral", "ttl": "1h"}


def test_anchor_string_content_becomes_block_with_marker() -> None:
    messages = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "привет"},
    ]
    out = apply_cache_anchor(messages)
    assert out[0] == {"role": "system", "content": "sys"}
    assert out[1]["content"] == [
        {"type": "text", "text": "привет", "cache_control": MARKER}
    ]


def test_anchor_does_not_mutate_source() -> None:
    messages = [{"role": "user", "content": "исходник"}]
    apply_cache_anchor(messages)
    assert messages[0]["content"] == "исходник"


def test_anchor_stable_count_limits_point() -> None:
    """stable_count отсекает волатильный хвост — точка не уезжает на него."""
    messages = [
        {"role": "user", "content": "старое"},
        {"role": "assistant", "content": "стабильный ответ"},
        {"role": "user", "content": "волатильный хвост"},
    ]
    out = apply_cache_anchor(messages, stable_count=2)
    assert isinstance(out[1]["content"], list)
    assert out[1]["content"][-1]["cache_control"] == MARKER
    assert out[2]["content"] == "волатильный хвост"


def test_anchor_stable_count_zero_changes_nothing() -> None:
    messages = [{"role": "user", "content": "x"}]
    assert apply_cache_anchor(messages, stable_count=0) == messages


def test_anchor_skips_empty_content() -> None:
    """У assistant с tool_calls content=None — кэшировать у него нечего."""
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": "вопрос"},
        {"role": "assistant", "content": None},
    ]
    out = apply_cache_anchor(messages)
    assert isinstance(out[0]["content"], list)
    assert out[1]["content"] is None


def test_anchor_multimodal_marks_last_text_block() -> None:
    """Мультимодальное сообщение: маркер на текст, не на картинку."""
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "что тут"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
            ],
        }
    ]
    out = apply_cache_anchor(messages)
    blocks = out[0]["content"]
    assert blocks[0]["cache_control"] == MARKER
    assert "cache_control" not in blocks[1]


def test_anchor_empty_messages() -> None:
    assert apply_cache_anchor([]) == []


def test_anchor_all_empty_content_returns_as_is() -> None:
    messages = [{"role": "assistant", "content": ""}]
    assert apply_cache_anchor(messages) == messages


# ---------- LLMClient.complete: интеграция ----------


@pytest.mark.asyncio
async def test_complete_anthropic_anchors_message_not_toplevel() -> None:
    client, fake = _client_with(_ok_response())
    await client.complete(
        model="anthropic/claude-haiku-5.5",
        messages=[
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "старый вопрос"},
            {"role": "assistant", "content": "старый ответ"},
            {"role": "user", "content": "hi"},
        ],
        max_tokens=64,
    )
    # top-level флаг больше не отправляется: он давал 0% попаданий
    assert "extra_body" not in fake.last_kwargs
    sent = fake.last_kwargs["messages"]
    # точка кэша — на последнем СТАБИЛЬНОМ сообщении (старый ответ), а не
    # на свежем вопросе, который в каждом ходе уникален
    assert sent[2]["content"] == [
        {"type": "text", "text": "старый ответ", "cache_control": MARKER}
    ]
    assert sent[3]["content"] == "hi"
    assert sent[0]["content"] == "sys"


@pytest.mark.asyncio
async def test_complete_anthropic_anchors_system_when_nothing_else_stable() -> None:
    """Первый запрос сессии: стабилен только system — точка на нём."""
    client, fake = _client_with(_ok_response())
    await client.complete(
        model="anthropic/claude-haiku-5.5",
        messages=[
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
        ],
        max_tokens=64,
    )
    sent = fake.last_kwargs["messages"]
    assert sent[0]["content"] == [
        {"type": "text", "text": "sys", "cache_control": MARKER}
    ]
    assert sent[1]["content"] == "hi"


@pytest.mark.asyncio
async def test_complete_non_anthropic_has_no_anchor() -> None:
    client, fake = _client_with(_ok_response())
    await client.complete(
        model="openai/gpt-6-luna",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=64,
    )
    assert "extra_body" not in fake.last_kwargs
    assert fake.last_kwargs["messages"][0]["content"] == "hi"


@pytest.mark.asyncio
async def test_complete_anthropic_keeps_sticky_header() -> None:
    client, fake = _client_with(_ok_response())
    await client.complete(
        model="anthropic/claude-haiku-5.5",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=64,
        session_id="session-123",
    )
    assert fake.last_kwargs["extra_headers"] == {"x-session-id": "session-123"}
