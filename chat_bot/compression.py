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
from chat_bot.models import DEFAULT_CONTEXT_BUDGET

logger = logging.getLogger(__name__)

MIN_TOTAL = 10  # минимум сообщений, при котором вообще имеет смысл сжимать
MIN_OLD_SHARE = 0.2  # если старая часть меньше этой доли — сжатие не выгодно
_TOKENS_PER_CHAR = 3  # грубая эвристика: 1 токен ≈ 3 символа (RU+EN)
# Изображение не считается по символам: в content его нет. Замер на живом
# RouterAI: 8x8 PNG = 30 prompt-токенов у Claude и 1507 у GPT-6 Luna.
# Берём с запасом — недооценка ломает триггер компрессии.
_TOKENS_PER_IMAGE = 1_600
PTL_MAX_RETRIES = 3
_PTL_DROP_FRACTION = 0.2
_MAX_FAIL_STREAK = 2
_COOLDOWN_TURNS = 5  # сколько ходов пропускать сжатие после серии ошибок

# Границы коэффициента «эвристика → шкала провайдера». На вырожденных данных
# (очень короткий запрос при длинном system-промпте, либо остаток истории
# сразу после сжатия) отношение last_input/last_estimate улетает в 6-7, и
# прирост на два сообщения взводил сжатие вдвое раньше порога. Тот же клэмп —
# в agent-coder/agent/loop.py (RATIO_FLOOR/RATIO_CEIL) и compression.py.
RATIO_FLOOR = 0.5
RATIO_CEIL = 2.0

# Зазор между окном суммаризатора и порогом сжатия (как
# SUMMARY_MIN_CONTEXT_RATIO в agent-coder/agent/compression.py). При <1.25
# old-блок вплотную подходит к контексту суммаризатора, и живое сжатие
# падает в ContextLengthError — это видно не на старте, а в рантайме.
SUMMARY_MIN_CONTEXT_RATIO = 1.25

SUMMARY_SYSTEM = (
    "Ты сжимаешь историю диалога. Сохрани факты, решения, имена, числа, "
    "пути и незавершённые задачи. Пиши кратко, по-русски, без вступлений."
)

# Сигнатура: (model, messages, max_tokens) -> текст ответа.
Summarizer = Callable[[str, list[dict[str, str]], int], Awaitable[str]]

# Сигнатура: (выброшенные сообщения) -> сколько записано (0 — не удалось).
# Сжатие выбрасывает старые сообщения безвозвратно, поэтому вызывающий может
# передать сюда архиватор (см. chat_bot/history_archive.py). Модуль про пути
# и файлы ничего не знает — только отдаёт список.
Archiver = Callable[[list[Message]], int]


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
    погрешность 20-30% компенсируется тем, что бюджет берётся с запасом до
    ценового тира (`pricing.TIER_SAFETY_GAP`), см. docs/COMPRESSION_COST.md.
    """
    chars = sum(len(m.content) for m in messages)
    images = sum(len(m.images) for m in messages)
    return chars // _TOKENS_PER_CHAR + images * _TOKENS_PER_IMAGE


def effective_tokens(
    history: list[Message],
    last_input_tokens: int = 0,
    last_estimate_tokens: int = 0,
) -> int:
    """Размер запроса в токенах: факт провайдера + прирост сверх него.

    `estimate_tokens` недооценивает в 2-3 раза: она считает только `content`
    истории, а провайдер видит ещё system-промпт, обвязку и file_parts.
    На живой сессии chat_bot эвристика дала 23K там, где RouterAI выставил
    ~56K input-токенов.

    Поэтому базой служит `last_input_tokens` — фактический usage предыдущего
    запроса, а приращение считается по эвристике и масштабируется на
    отношение факт/эвристика, снятое на том же наборе сообщений.
    Пока факта нет (новая сессия, сразу после сжатия) — коэффициент 1.0.

    Коэффициент зажимается в `[RATIO_FLOOR, RATIO_CEIL]`: на вырожденных
    данных (очень короткий запрос с длинным system-промптом, либо остаток
    истории сразу после сжатия) отношение улетает в 6-7, и один «прирост»
    на 2 сообщения взводил сжатие вдвое раньше порога. Тот же клэмп — в
    agent-coder/agent/loop.py (RATIO_FLOOR/RATIO_CEIL).
    """
    estimate = estimate_tokens(history)
    if last_input_tokens <= 0:
        return estimate
    # Насколько эвристика отстаёт от провайдера на известной точке.
    ratio = 1.0
    if last_estimate_tokens > 0:
        ratio = last_input_tokens / last_estimate_tokens
        ratio = min(max(ratio, RATIO_FLOOR), RATIO_CEIL)
    # Прирост относительно сохранённой оценки — новые сообщения после запроса.
    delta = max(0, estimate - last_estimate_tokens)
    return last_input_tokens + int(delta * ratio)


def provider_ratio(last_input_tokens: int = 0, last_estimate_tokens: int = 0) -> float:
    """Коэффициент «эвристика → шкала провайдера»: last_input / last_estimate.

    Эвристика `estimate_tokens` систематически занижает: в agent-coder на
    живой сессии она дала 41K там, где провайдер выставил ~79K. Логи
    сжатия и сообщения пользователю должны показывать калиброванное
    значение, иначе «сжали 41K» при реальных 79K.

    Клэмп тот же, что в `effective_tokens` (RATIO_FLOOR..RATIO_CEIL).
    Без факта (новая сессия, сразу после сжатия) — 1.0.
    """
    if last_input_tokens <= 0 or last_estimate_tokens <= 0:
        return 1.0
    ratio = last_input_tokens / last_estimate_tokens
    return min(max(ratio, RATIO_FLOOR), RATIO_CEIL)


def should_compress(
    history: list[Message],
    keep_recent: int,
    budget: int = DEFAULT_CONTEXT_BUDGET,
    last_input_tokens: int = 0,
    last_estimate_tokens: int = 0,
) -> bool:
    """Пора ли сжимать: сообщений достаточно И токены доросли до бюджета.

    `budget` — абсолютный предел истории для ОСНОВНОЙ модели (не
    суммаризатора), берётся из `pricing.compression_budget()`: он посчитан из
    цены модели и уже зажат ниже ценового тира с зазором. Доля от порога тира
    (прежний `threshold * 0.25`) не годилась: у моделей без тира она взводила
    сжатие на 25-32K, где удорожания нет вовсе, — чистый убыток.

    last_input_tokens/last_estimate_tokens — факт usage предыдущего запроса
    и оценка тех же сообщений (см. `effective_tokens`).
    """
    split_idx = split_point(history, keep_recent)
    if split_idx is None:
        return False
    tokens = effective_tokens(history, last_input_tokens, last_estimate_tokens)
    result = tokens >= budget
    if not result:
        logger.info(
            "compression trigger not met: tokens=%d < budget=%d (fact=%d est=%d)",
            tokens,
            budget,
            last_input_tokens,
            last_estimate_tokens,
        )
    return result


def split_point(history: list[Message], keep_recent: int) -> int | None:
    """Индекс, до которого сообщения уходят в сводку; None — сжимать не нужно."""
    total = len(history)
    if total < MIN_TOTAL:
        return None
    cut = total - keep_recent
    if cut <= 0:
        return None
    old_share = cut / total
    if old_share < MIN_OLD_SHARE:
        logger.info(
            "split_point blocked: old_share=%.2f < MIN_OLD_SHARE=%.2f (cut=%d/%d)",
            old_share,
            MIN_OLD_SHARE,
            cut,
            total,
        )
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
    budget: int = DEFAULT_CONTEXT_BUDGET,
    last_input_tokens: int = 0,
    last_estimate_tokens: int = 0,
    archive: Archiver | None = None,
    force: bool = False,
) -> list[Message] | None:
    """Сжать историю. Возвращает новый список сообщений или None, если не сжато.

    При успехе обновляет state.summary. При ошибке — увеличивает fail_streak.

    Триггер — по токенам (should_compress): защита от удорожания input при
    приближении к бюджету основной модели. `budget` — абсолютный предел
    истории из `pricing.compression_budget()`. Считается от факта usage
    провайдера, если он известен (см. effective_tokens).
    PTL-retry ниже — уже про переполнение контекста САМОГО суммаризатора.

    `archive` (необязательный) получает выброшенную часть диалога: сжатие
    само её не сохраняет, и без архивара детали исчезают навсегда.
    `force=True` запускает сжатие независимо от токен-бюджета и cooldown,
    чтобы не допустить вытеснения начала истории на жёстком лимите сообщений.
    """
    if state.cooldown > 0 and not force:
        logger.info(
            "compress blocked: cooldown=%d (fail_streak=%d)",
            state.cooldown,
            state.fail_streak,
        )
        return None
    if not force and not should_compress(
        history,
        keep_recent,
        budget,
        last_input_tokens=last_input_tokens,
        last_estimate_tokens=last_estimate_tokens,
    ):
        return None
    cut = split_point(history, keep_recent)
    if cut is None:  # недостаточно истории даже для принудительного сжатия
        return None

    old = history[:cut]
    recent = history[cut:]
    previous = state.summary
    # Оригинал до PTL-урезаний: в архив должен попасть полный текст, иначе
    # архив теряет ровно тот кусок, ради которого его и завели.
    oldest = old
    # Оценку «до» снимаем, пока в history ещё лежит несжатая часть. В лог
    # идёт калиброванное значение (шкала провайдера): сырая эвристика
    # занижает в ~2 раза, и «сжали 41K» при реальных 79K выглядит как ошибка.
    ratio = provider_ratio(last_input_tokens, last_estimate_tokens)
    tokens_before = round(estimate_tokens(history) * ratio)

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
        state.cooldown = 0
        state.last_error = ""
        state.stats.append(f"сжато {len(history)}→{len(recent) + 1}")
        # Калиброванный размер после сжатия: сводка + оставшиеся сообщения.
        # Сводку считаем по её тексту, а не через Message: Role — это
        # Literal["user", "assistant"], system-сообщение в истории сессии не
        # живёт (оно собирается в build_context из state.summary).
        summary_tokens = len(state.summary) // _TOKENS_PER_CHAR
        tokens_after = round((estimate_tokens(recent) + summary_tokens) * ratio)
        logger.info(
            "compress: %d сообщений → %d, ~%d → ~%d токенов (ratio=%.2f)",
            len(history),
            len(recent) + 1,
            tokens_before,
            tokens_after,
            ratio,
        )
        _archive_old(archive, oldest)
        return recent

    _register_failure(state, "контекст суммаризатора переполнен")
    return None


def _archive_old(archive: Archiver | None, old: list[Message]) -> None:
    """Отдать выброшенную часть архивару. Его ошибки сжатие не отменяют."""
    if archive is None or not old:
        return
    try:
        archived = archive(old)
    except Exception:
        logger.exception("history archive failed")
        return
    if archived:
        logger.info("compression: %d сообщений заархивировано", archived)


def _register_failure(state: CompressionState, error: str) -> None:
    state.fail_streak += 1
    state.last_error = error
    logger.warning("compression failed (%d): %s", state.fail_streak, error)
    if state.fail_streak >= _MAX_FAIL_STREAK:
        state.cooldown = _COOLDOWN_TURNS
        state.fail_streak = 0


def summary_model_problem(
    summary_model: str,
    *,
    budget: int | None = None,
) -> str | None:
    """Почему суммаризатор непригоден при текущем бюджете сжатия.

    None — всё в порядке. Иначе — текст проблемы для лога на старте.
    Проверяем то, что реально ломает сжатие в рантайме: неизвестная модель
    (нулевой context → платное сжатие не считается и не диагностируется)
    и нехватка окна под сжимаемый блок. Триггер срабатывает на `budget`
    токенах, поэтому окно суммаризатора должно быть заметно больше (см.
    SUMMARY_MIN_CONTEXT_RATIO).
    Логика повторяет agent-coder/agent/compression.py:summary_model_problem.
    """
    from chat_bot.model_catalog import catalog
    from chat_bot.models import get_model

    info = catalog.get(summary_model) or get_model(summary_model)
    context = info.capabilities.context_window if info is not None else 0
    if context <= 0:
        return (
            f"SUMMARY_MODEL={summary_model!r} неизвестен: нет context — "
            "сжатие истории работать не будет"
        )
    limit = budget if budget is not None else DEFAULT_CONTEXT_BUDGET
    need = int(limit * SUMMARY_MIN_CONTEXT_RATIO)
    if context < need:
        return (
            f"SUMMARY_MODEL={summary_model!r}: context={context}, а бюджет сжатия "
            f"{int(limit)} требует минимум {need} (×{SUMMARY_MIN_CONTEXT_RATIO}) — "
            "сжатие упрётся в context-length"
        )
    return None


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
