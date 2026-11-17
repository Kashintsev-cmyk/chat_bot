"""Сжатие истории диалога: суммаризация старой части через SUMMARY_MODEL.

Логика повторяет agent-coder/agent/compression.py:
- сжимаем только если сообщений >= MIN_TOTAL и старая часть не слишком мала;
- последние keep_recent сообщений остаются дословно;
- при ошибке переполнения контекста суммаризатора отбрасываем самые старые
  раунды (PTL-retry, до PTL_MAX_RETRIES раз, по _PTL_DROP_FRACTION за раз);
- после _MAX_FAIL_STREAK неудач подряд сжатие временно отключается.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from chat_bot.llm import ContextLengthError, LLMError
from chat_bot.messages import Message

logger = logging.getLogger(__name__)

MIN_TOTAL = 10  # минимум сообщений, при котором вообще имеет смысл сжимать
MIN_OLD_SHARE = 0.2  # если старая часть меньше этой доли — сжатие не выгодно
_TOKENS_PER_CHAR = 3  # грубая эвристика: 1 токен ≈ 3 символа (RU+EN)
# Изображение не считается по символам: в content его нет. Замер на живом
# RouterAI: 8x8 PNG = 30 prompt-токенов у Claude и 1507 у GPT-6 Luna Pro.
# Берём с запасом — недооценка ломает триггер компрессии.
_TOKENS_PER_IMAGE = 1_600
_COMPRESS_TRIGGER_RATIO = 0.8  # триггер по токенам: 80% long_context_threshold
PTL_MAX_RETRIES = 3
_PTL_DROP_FRACTION = 0.2
_MAX_FAIL_STREAK = 2
_COOLDOWN_TURNS = 5  # сколько ходов пропускать сжатие после серии ошибок

SUMMARY_SYSTEM = (
    "Ты сжимаешь историю диалога. Сохрани факты, решения, имена, числа, "
    "пути и незавершённые задачи. Пиши кратко, по-русски, без вступлений."
)

# Сигнатура: (model, messages, max_tokens) -> текст ответа.
Summarizer = Callable[[str, list[dict[str, str]], int], Awaitable[str]]


@dataclass
class CompressionState:
    """Состояние сжатия, живёт вместе с сессией пользователя."""

    summary: str = ""
    fail_streak: int = 0
    cooldown: int = 0
    last_error: str = ""
    stats: list[str] = field(default_factory=list)

    def tick(self) -> None:
        """Вызывается на каждом ходе: уменьшает cooldown."""
        if self.cooldown > 0:
            self.cooldown -= 1

    def clear(self) -> None:
        self.summary = ""
        self.fail_streak = 0
        self.cooldown = 0
        self.last_error = ""
        self.stats.clear()


def estimate_tokens(messages: list[Message]) -> int:
    """Грубая оценка токенов: len(content) / 3 + картинки по _TOKENS_PER_IMAGE.

    Не для биллинга (там — usage из RouterAI). Для триггера компрессии:
    20-30%% погрешности компенсируются запасом _COMPRESS_TRIGGER_RATIO.
    """
    chars = sum(len(m.content) for m in messages)
    images = sum(len(m.images) for m in messages)
    return chars // _TOKENS_PER_CHAR + images * _TOKENS_PER_IMAGE


def should_compress(
    history: list[Message],
    keep_recent: int,
    long_context_threshold: int,
    trigger_ratio: float = _COMPRESS_TRIGGER_RATIO,
) -> bool:
    """Пора ли сжимать: сообщений достаточно И токены близко к порогу удорожания.

    long_context_threshold — из caps выбранной ОСНОВНОЙ модели (не суммаризатора):
    компрессия защищает от удорожания input основного запроса.
    """
    if split_point(history, keep_recent) is None:
        return False
    return estimate_tokens(history) >= long_context_threshold * trigger_ratio


def split_point(history: list[Message], keep_recent: int) -> int | None:
    """Индекс, до которого сообщения уходят в сводку; None — сжимать не нужно."""
    total = len(history)
    if total < MIN_TOTAL:
        return None
    cut = total - keep_recent
    if cut <= 0:
        return None
    if cut / total < MIN_OLD_SHARE:
        return None
    # Старая часть должна начинаться с user и заканчиваться assistant,
    # чтобы не резать раунд посередине.
    while cut > 0 and history[cut].role != "user":
        cut -= 1
    return cut if cut > 0 else None


def _transcript(messages: list[Message]) -> str:
    lines = []
    for m in messages:
        who = "Пользователь" if m.role == "user" else "Ассистент"
        text = m.content
        if m.has_images:
            mark = f"[изображений: {len(m.images)}]"
            text = f"{mark} {text}" if text else mark
        lines.append(f"{who}: {text}")
    return "\n\n".join(lines)


def drop_oldest_rounds(old: list[Message]) -> list[Message]:
    """Отбросить самые старые раунды (пары user+assistant), не меньше одного."""
    rounds = len(old) // 2
    drop_rounds = max(1, int(rounds * _PTL_DROP_FRACTION))
    return old[min(len(old), drop_rounds * 2) :]


async def compress(
    state: CompressionState,
    history: list[Message],
    keep_recent: int,
    summary_model: str,
    summarize: Summarizer,
    max_tokens: int = 2048,
    long_context_threshold: int = 100_000,
) -> list[Message] | None:
    """Сжать историю. Возвращает новый список сообщений или None, если не сжато.

    При успехе обновляет state.summary. При ошибке — увеличивает fail_streak.

    Триггер — по токенам (should_compress): защита от удорожания input при
    превышении long_context_threshold основной модели (0.8 * threshold).
    PTL-retry ниже — уже про переполнение контекста САМОГО суммаризатора.
    """
    if state.cooldown > 0:
        return None
    if not should_compress(history, keep_recent, long_context_threshold):
        return None
    cut = split_point(history, keep_recent)
    if cut is None:  # defensive: should_compress уже проверил
        return None

    old = history[:cut]
    recent = history[cut:]
    previous = state.summary

    for attempt in range(PTL_MAX_RETRIES + 1):
        prompt_body = _transcript(old)
        if previous:
            prompt_body = f"Предыдущая сводка:\n{previous}\n\n{prompt_body}"
        messages = [
            {"role": "system", "content": SUMMARY_SYSTEM},
            {"role": "user", "content": prompt_body},
        ]
        try:
            summary = await summarize(summary_model, messages, max_tokens)
        except ContextLengthError:
            if attempt == PTL_MAX_RETRIES or len(old) <= 2:
                break
            old = drop_oldest_rounds(old)
            logger.info("compression PTL retry %d: old=%d", attempt + 1, len(old))
            continue
        except LLMError as exc:
            _register_failure(state, str(exc))
            return None

        state.summary = summary.strip() or previous
        state.fail_streak = 0
        state.last_error = ""
        state.stats.append(f"сжато {len(history)}→{len(recent) + 1}")
        return recent

    _register_failure(state, "контекст суммаризатора переполнен")
    return None


def _register_failure(state: CompressionState, error: str) -> None:
    state.fail_streak += 1
    state.last_error = error
    logger.warning("compression failed (%d): %s", state.fail_streak, error)
    if state.fail_streak >= _MAX_FAIL_STREAK:
        state.cooldown = _COOLDOWN_TURNS
        state.fail_streak = 0


def build_context(
    state: CompressionState, history: list[Message], system: str
) -> list[dict[str, Any]]:
    """Собрать сообщения для основного запроса: system + сводка + история."""
    messages: list[dict[str, Any]] = []
    parts: list[str] = []
    if system:
        parts.append(system)
    if state.summary:
        parts.append(f"Сводка диалога:\n{state.summary}")
    if parts:
        messages.append({"role": "system", "content": "\n\n".join(parts)})
    messages.extend(m.as_dict() for m in history)
    return messages
