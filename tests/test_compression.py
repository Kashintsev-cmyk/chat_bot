"""Компрессия истории: порог, суммаризация, PTL-retry, cooldown, контекст."""

from __future__ import annotations

import pytest

from chat_bot.compression import (
    MIN_TOTAL,
    CompressionState,
    build_context,
    compress,
    split_point,
)
from chat_bot.llm import ContextLengthError, LLMError
from chat_bot.messages import Message


def _dialog(pairs: int) -> list[Message]:
    msgs: list[Message] = []
    for i in range(pairs):
        msgs.append(Message(role="user", content=f"q{i}"))
        msgs.append(Message(role="assistant", content=f"a{i}"))
    return msgs


def test_split_point_none_when_short() -> None:
    assert split_point(_dialog(2)) is None


def test_split_point_selects_entire_history() -> None:
    history = _dialog(8)
    assert split_point(history) == len(history)


def test_split_point_selects_all_when_history_is_long_enough() -> None:
    history = _dialog(6)
    assert split_point(history) == len(history)


def test_split_point_threshold_constant() -> None:
    assert MIN_TOTAL == 10
    assert split_point(_dialog(4)) is None


def _history_with_document(doc_chars: int) -> list[Message]:
    """Диалог из 10 сообщений, где первое пользовательское — большой документ."""
    msgs = _dialog(5)
    msgs[0] = Message(role="user", content="d" * doc_chars)
    return msgs


def test_large_text_document_triggers_compression_at_budget() -> None:
    """Документ 150K символов ≈ 50K токенов по эвристике (len/3)."""
    history = _history_with_document(150_000)
    assert should_compress(history, budget=40_000) is True
    assert should_compress(history, budget=60_000) is False


def test_large_document_alone_does_not_compress_short_history() -> None:
    """Один документ без достаточной истории не сжимается: сводить нечего."""
    history = [Message(role="user", content="d" * 500_000)]
    assert should_compress(history, budget=1_000) is False


def test_document_at_25mb_exceeds_any_budget_below_it() -> None:
    """Документ 25 МБ (≈8M токенов по эвристике) — триггер срабатывает."""
    history = _history_with_document(25_000_000)
    assert should_compress(history, budget=1_000_000) is True


async def test_compress_summarizes_entire_history_without_raw_tail() -> None:
    history = _dialog(8)
    state = CompressionState()
    calls: list[str] = []

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        calls.append(model)
        return "  краткая сводка  "

    result = await compress(
        state,
        history,
        summary_model="m-haiku",
        summarize=fake,
        budget=0,
    )
    assert result is not None
    assert result == []
    assert state.summary == "краткая сводка"
    assert calls == ["m-haiku"]


async def test_compress_ptl_retry_drops_old_rounds() -> None:
    history = _dialog(12)
    state = CompressionState()
    sizes: list[int] = []

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        sizes.append(len(msgs[1]["content"]))
        if len(sizes) == 1:
            raise ContextLengthError("maximum context length exceeded")
        return "ok"

    result = await compress(
        state,
        history,
        summary_model="m",
        summarize=fake,
        budget=0,
    )
    assert result is not None
    assert len(sizes) == 2
    assert sizes[1] < sizes[0]


async def test_compress_failure_increments_streak_then_cooldown() -> None:
    history = _dialog(8)
    state = CompressionState()

    async def boom(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        raise LLMError("500")

    for _ in range(2):
        assert (
            await compress(
                state,
                history,
                summary_model="m",
                summarize=boom,
                budget=0,
            )
            is None
        )
    assert state.cooldown > 0
    # Во время cooldown сжатие не вызывается вовсе.
    called = False

    async def never(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        nonlocal called
        called = True
        return "x"

    assert (
        await compress(
            state,
            history,
            summary_model="m",
            summarize=never,
            budget=0,
        )
        is None
    )
    assert called is False


def test_build_context_includes_system_and_summary() -> None:
    state = CompressionState(summary="сводка")
    history = [Message(role="user", content="привет")]
    ctx = build_context(state, history, system="будь краток")
    assert ctx[0]["role"] == "system"
    assert "будь краток" in ctx[0]["content"]
    assert "сводка" in ctx[0]["content"]
    assert ctx[1] == {"role": "user", "content": "привет"}


def test_build_context_without_system_or_summary() -> None:
    ctx = build_context(CompressionState(), [Message(role="user", content="x")], "")
    assert ctx == [{"role": "user", "content": "x"}]


@pytest.mark.parametrize("n", [0, 1])
def test_split_point_tiny_history(n: int) -> None:
    assert split_point(_dialog(n)) is None


# ---------- P1.1: триггер по токенам ----------

from chat_bot.compression import (  # noqa: E402
    effective_tokens,
    estimate_tokens,
    should_compress,
)


def _msgs(n: int, content: str = "x" * 30) -> list[Message]:
    """n сообщений по len(content) символов (чередование user/assistant)."""
    return [
        Message(role="user" if i % 2 == 0 else "assistant", content=content)
        for i in range(n)
    ]


def test_estimate_tokens_empty():
    assert estimate_tokens([]) == 0


def test_estimate_tokens_scales_linearly():
    small = _msgs(10, "x" * 30)
    big = _msgs(10, "x" * 300)
    assert estimate_tokens(big) == 10 * estimate_tokens(small)


def test_should_compress_below_min_total():
    h = _msgs(MIN_TOTAL - 1, "x" * 10_000)
    assert not should_compress(h, budget=100_000)


def test_should_compress_at_budget_triggers():
    """Триггер — абсолютный бюджет: ровно 40K токенов при бюджете 40K."""
    history = _msgs(30, "x" * 4_000)  # 30 * 4000 // 3 = 40K токенов
    assert estimate_tokens(history) == 40_000
    assert should_compress(history, budget=40_000)


def test_should_compress_just_below_budget_no_trigger():
    """Один токен ниже бюджета — ещё рано: событие сжатия стоит ~10 ходов."""
    history = _msgs(30, "x" * 4_000)  # 40K токенов
    assert not should_compress(history, budget=40_001)


def test_should_compress_below_budget():
    h = _msgs(20, "x" * 30)  # ~200 токенов
    assert not should_compress(h, budget=45_000)


def test_should_compress_above_budget():
    # 30 сообщений * 10_000 симв. // 3 = 100K токенов; бюджет 45K — триггер
    h = _msgs(30, "x" * 10_000)
    assert should_compress(h, budget=45_000)


def test_should_compress_at_budget_without_old_share_rule():
    h = _msgs(10, "x" * 100_000)  # достаточно сообщений, бюджет превышен
    assert should_compress(h, budget=100_000)


def test_should_compress_high_budget_no_trigger():
    h = _msgs(30, "x" * 10_000)  # ~100K токенов
    assert not should_compress(h, budget=200_000)


def test_default_budget_is_the_registry_one():
    """Дефолт не дублирует число: одно значение — в реестре моделей."""
    from chat_bot.compression import DEFAULT_CONTEXT_BUDGET as COMPRESSION_DEFAULT
    from chat_bot.models import DEFAULT_CONTEXT_BUDGET as MODELS_DEFAULT

    assert COMPRESSION_DEFAULT == MODELS_DEFAULT
    assert COMPRESSION_DEFAULT > 0


# ---------- P1.1c: триггер от ФАКТА usage провайдера ----------


def test_effective_tokens_without_fact_is_estimate():
    h = _msgs(10, "x" * 30)
    assert effective_tokens(h) == estimate_tokens(h)


def test_effective_tokens_uses_provider_fact():
    """Эвристика дала 100, провайдер выставил 300 — база 300."""
    h = _msgs(10, "x" * 30)
    est = estimate_tokens(h)
    assert est > 0
    assert effective_tokens(h, last_input_tokens=300, last_estimate_tokens=est) == 300


def test_effective_tokens_scales_delta_by_fact_ratio():
    """Прирост сверх сохранённой оценки масштабируется на факт/эвристику."""
    base = _msgs(10, "x" * 30)
    est_base = estimate_tokens(base)
    # Факт вдвое больше эвристики — коэффициент 2.
    fact = est_base * 2
    grown = base + _msgs(2, "x" * 30)  # +2 сообщения
    delta = estimate_tokens(grown) - est_base
    got = effective_tokens(grown, last_input_tokens=fact, last_estimate_tokens=est_base)
    assert got == fact + delta * 2


def test_effective_tokens_ignores_negative_delta():
    """История стала короче (обрезка/сжатие) — не уходим ниже факта."""
    base = _msgs(10, "x" * 30)
    est_base = estimate_tokens(base)
    shrunk = base[:4]
    got = effective_tokens(
        shrunk, last_input_tokens=est_base * 2, last_estimate_tokens=est_base
    )
    assert got == est_base * 2


def test_should_compress_uses_provider_fact():
    """Эвристика ниже порога, но факт провайдера — выше: триггер есть.

    Ровно ситуация chat_bot: estimate=23K, факт RouterAI=56K, порог 80K
    при триггере 0.8 → 64K не берём, но при пороге 60K срабатывает.
    """
    h = _msgs(20, "x" * 100)  # ~666 токенов по эвристике
    est = estimate_tokens(h)
    assert not should_compress(h, budget=100_000)
    assert should_compress(
        h,
        budget=100_000,
        last_input_tokens=est * 200,  # факт в 200 раз больше эвристики
        last_estimate_tokens=est,
    )


# ---------- P2: архив выброшенной части ----------


async def test_compress_archives_full_old_block() -> None:
    """Архивар получает ровно выброшенную часть — и до всяких PTL-урезаний."""
    history = _dialog(8)
    state = CompressionState()
    seen: list[list[str]] = []

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        return "сводка"

    def archive(messages: list[Message]) -> int:
        seen.append([m.content for m in messages])
        return len(messages)

    result = await compress(
        state,
        history,
        summary_model="m",
        summarize=fake,
        budget=0,
        archive=archive,
    )
    assert result is not None
    # Архив — ровно выброшенная часть, а не recent.
    assert seen[0] == [m.content for m in history[: len(history) - len(result)]]
    assert len(seen[0]) == len(history) - len(result)


async def test_compress_archives_original_before_ptl_drop() -> None:
    """PTL-retry урезает prompt суммаризатора, но в архив идёт полный old-блок."""
    history = _dialog(12)
    state = CompressionState()
    archived: list[int] = []
    attempts = 0

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ContextLengthError("maximum context length exceeded")
        return "ok"

    def archive(messages: list[Message]) -> int:
        archived.append(len(messages))
        return len(messages)

    result = await compress(
        state,
        history,
        summary_model="m",
        summarize=fake,
        budget=0,
        archive=archive,
    )
    assert result is not None
    assert attempts == 2
    assert archived == [len(history) - len(result)]


async def test_compress_archive_failure_does_not_break_result() -> None:
    """Ошибка архивара — лог, но сжатие состоялось."""
    history = _dialog(8)
    state = CompressionState()

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        return "сводка"

    def boom(messages: list[Message]) -> int:
        raise RuntimeError("архив сломан")

    result = await compress(
        state,
        history,
        summary_model="m",
        summarize=fake,
        budget=0,
        archive=boom,
    )
    assert result is not None
    assert state.summary == "сводка"


async def test_compress_without_archive_still_works() -> None:
    history = _dialog(8)
    state = CompressionState()

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        return "сводка"

    assert (
        await compress(
            state,
            history,
            summary_model="m",
            summarize=fake,
            budget=0,
        )
        is not None
    )


async def test_compress_not_triggered_does_not_archive() -> None:
    """Ниже порога сжатие не идёт — и архив не трогаем."""
    calls: list[int] = []

    def archiver(msgs):
        calls.append(len(msgs))
        return len(msgs)

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        return "не должно вызваться"

    result = await compress(
        CompressionState(),
        _dialog(3),
        summary_model="m",
        summarize=fake,
        budget=0,
        archive=archiver,
    )
    assert result is None
    assert calls == []


async def test_force_compression_bypasses_budget_and_cooldown() -> None:
    state = CompressionState(cooldown=5, fail_streak=1)
    calls = 0

    async def fake(model: str, msgs: list[dict[str, str]], mt: int) -> str:
        nonlocal calls
        calls += 1
        return "сводка"

    result = await compress(
        state,
        _dialog(10),
        summary_model="m",
        summarize=fake,
        budget=1_000_000,
        force=True,
    )

    assert result is not None
    assert result == []
    assert calls == 1
    assert state.summary == "сводка"
    assert state.cooldown == 0


# ---------- P2b: пригодность суммаризатора ----------


def test_summary_model_problem_ok_for_known_model() -> None:
    from chat_bot.compression import summary_model_problem
    from chat_bot.models import MODEL_IDS

    assert summary_model_problem(MODEL_IDS[0]) is None


def test_summary_model_problem_unknown_model() -> None:
    from chat_bot.compression import summary_model_problem

    problem = summary_model_problem("nope/unknown-model")
    assert problem is not None
    assert "неизвестна" in problem


def test_summary_model_problem_narrow_context_for_high_threshold() -> None:
    """Порог сжатия 1.25× больше окна модели — сжатие упрётся в context-length."""
    from chat_bot.compression import summary_model_problem
    from chat_bot.models import MODEL_IDS

    # Окно всех моделей каталога — ~1M; просим порог, который заведомо больше.
    problem = summary_model_problem(MODEL_IDS[0], budget=10_000_000)
    assert problem is not None
    assert "context" in problem


def test_summary_model_problem_ratio_gap_constant() -> None:
    from chat_bot.compression import SUMMARY_MIN_CONTEXT_RATIO

    assert SUMMARY_MIN_CONTEXT_RATIO > 1.0


def test_drop_oldest_rounds_public() -> None:
    from chat_bot.compression import drop_oldest_rounds

    h = _dialog(10)  # 20 сообщений
    dropped = drop_oldest_rounds(h)
    assert len(dropped) < len(h)
    assert len(dropped) >= 2


# ---------- калибровка эвристики в шкалу провайдера (порт 8cb3920) ----------


def test_provider_ratio_no_fact_defaults_to_one() -> None:
    """Нет факта провайдера (новая сессия, сразу после сжатия) → 1.0."""
    from chat_bot.compression import provider_ratio

    assert provider_ratio(0, 0) == 1.0


def test_provider_ratio_uses_measured_pair() -> None:
    from chat_bot.compression import provider_ratio

    assert provider_ratio(79_000, 41_660) == pytest.approx(1.896, rel=1e-3)


def test_provider_ratio_clamped() -> None:
    """Вырожденные отношения отсекаются: эвристика не может врать в 10 раз."""
    from chat_bot.compression import RATIO_CEIL, RATIO_FLOOR, provider_ratio

    assert provider_ratio(100_000, 1_000) == pytest.approx(RATIO_CEIL)
    assert provider_ratio(1_000, 100_000) == pytest.approx(RATIO_FLOOR)


def test_provider_ratio_ignores_half_measured_pair() -> None:
    """Ноль в одной половине пары → 1.0, а не деление на ноль."""
    from chat_bot.compression import provider_ratio

    assert provider_ratio(50_000, 0) == 1.0
    assert provider_ratio(0, 50_000) == 1.0


def test_effective_tokens_ratio_is_clamped() -> None:
    """Регресс: неограниченный ratio взводил сжатие вдвое раньше порога.

    Если предыдущий запрос был очень коротким (длинный system-промпт, мало
    истории), отношение факт/эвристика улетало в 6-7, и каждый новый токен
    истории умножался на это значение.
    """
    from chat_bot.compression import effective_tokens, estimate_tokens

    history = _dialog(5)  # 10 сообщений, эвристика ~ несколько десятков
    est = estimate_tokens(history)
    assert est > 0
    # Факт в 7 раз больше эвристики — вырожденный случай.
    result = effective_tokens(
        history, last_input_tokens=est * 7, last_estimate_tokens=est
    )
    # База — факт (он измерен), прирост 0 (история та же), ratio не раздувает.
    assert result == est * 7


def test_effective_tokens_growth_scaled_by_ratio() -> None:
    """Прирост истории масштабируется отношением, но не выше RATIO_CEIL."""
    from chat_bot.compression import RATIO_CEIL, effective_tokens, estimate_tokens

    history = [
        Message(role="user" if i % 2 == 0 else "assistant", content="x" * 300)
        for i in range(20)
    ]
    est = estimate_tokens(history)
    assert est == 2000  # 20 * 300 // 3
    # Прошлый запрос видел историю вдвое короче, а факт провайдера оказался
    # втрое больше той оценки → ratio=3.0 зажимается к RATIO_CEIL.
    half = est // 2
    result = effective_tokens(
        history, last_input_tokens=3 * half, last_estimate_tokens=half
    )
    assert result == 3 * half + int((est - half) * RATIO_CEIL)
