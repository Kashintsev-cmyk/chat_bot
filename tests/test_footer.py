"""Футер ответа: blockquote-стиль как render_usage в agent-coder."""

from chat_bot.bot import _cost_footer
from chat_bot.llm import Completion


def test_footer_blockquote_and_in_out() -> None:
    c = Completion(text="ok", input_tokens=100, output_tokens=50, cost=0.05)
    footer = _cost_footer("anthropic/claude-haiku-5.5", c)
    assert footer.startswith("\n\n<blockquote>")
    assert footer.endswith("</blockquote>")
    assert "💰" in footer
    assert "in 100" in footer
    assert "out 50" in footer
    assert "0.05₽" in footer
    # не показываем лишнее, если нули
    assert "🧠" not in footer
    assert "cache" not in footer


def test_footer_with_reasoning() -> None:
    c = Completion(
        text="ok",
        input_tokens=100,
        output_tokens=50,
        reasoning_tokens=200,
        cost=0.05,
    )
    footer = _cost_footer("openai/gpt-6-luna-pro", c)
    assert "🧠 200" in footer


def test_footer_with_cache() -> None:
    c = Completion(
        text="ok",
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=80,
        cost=0.05,
    )
    footer = _cost_footer("anthropic/claude-haiku-5.5", c)
    assert "cache 80" in footer


def test_footer_reasoning_and_cache_order() -> None:
    c = Completion(
        text="ok",
        input_tokens=10,
        output_tokens=20,
        reasoning_tokens=5,
        cache_read_tokens=8,
        cost=0.01,
    )
    footer = _cost_footer("openai/gpt-6-luna-pro", c)
    # in → out → 🧠 → cache → cost
    i_in = footer.index("in 10")
    i_out = footer.index("out 20")
    i_reason = footer.index("🧠 5")
    i_cache = footer.index("cache 8")
    i_cost = footer.index("0.01₽")
    assert i_in < i_out < i_reason < i_cache < i_cost


def test_footer_with_cache_write() -> None:
    """Первый запрос диалога: прогрев кэша виден отдельной метрикой."""
    c = Completion(
        text="ok",
        input_tokens=100,
        output_tokens=50,
        cache_write_tokens=1200,
        cost=0.05,
    )
    footer = _cost_footer("anthropic/claude-haiku-5.5", c)
    assert "write 1200" in footer
    assert "cache" not in footer  # cache_read=0 → метрики нет


def test_footer_cache_read_and_write_order() -> None:
    """cache (чтение) идёт перед write (запись) — как в agent-coder usage."""
    c = Completion(
        text="ok",
        input_tokens=10,
        output_tokens=20,
        cache_read_tokens=8,
        cache_write_tokens=400,
        cost=0.01,
    )
    footer = _cost_footer("anthropic/claude-haiku-5.5", c)
    assert footer.index("cache 8") < footer.index("write 400")
    assert footer.index("write 400") < footer.index("0.01₽")


def test_footer_omits_zero_cache_write() -> None:
    c = Completion(text="ok", input_tokens=1, output_tokens=1, cost=0.01)
    footer = _cost_footer("anthropic/claude-haiku-5.5", c)
    assert "write" not in footer


def test_footer_empty_when_cost_unknown() -> None:
    """Ни completion.cost, ни estimate_cost не дали — пустая строка."""
    c = Completion(text="ok", input_tokens=100, output_tokens=50, cost=None)
    footer = _cost_footer("unknown/unknown", c)
    assert footer == ""


def test_footer_falls_back_to_estimate() -> None:
    """completion.cost=None, но модель известна → estimate_cost подставит."""
    c = Completion(text="ok", input_tokens=100, output_tokens=50, cost=None)
    footer = _cost_footer("anthropic/claude-haiku-5.5", c)
    assert footer  # не пусто
    assert "₽" in footer


def test_footer_fallback_discounts_cached_tokens() -> None:
    """Без usage.cost оценка обязана считать кэш по дешёвой ставке.

    Haiku: 100K input, из них 80K из кэша → (20K*10.684843 + 80K*1.068484)/1e6.
    Если кэш не учитывать, вышло бы 1.07₽ вместо 0.30₽.
    """
    c = Completion(
        text="ok",
        input_tokens=100_000,
        output_tokens=0,
        cache_read_tokens=80_000,
        cost=None,
    )
    footer = _cost_footer("anthropic/claude-haiku-5.5", c)
    expected = (20_000 * 10.684843 + 80_000 * 1.068484) / 1_000_000
    assert f"{expected:.2f}₽" in footer
    assert "1.07₽" not in footer


def test_footer_fallback_uses_price_tier_not_compression_threshold() -> None:
    """У OpenAI ценовой тир 272K: 200K input наценки не даёт, 300K — даёт ×2."""
    below = Completion(text="ok", input_tokens=200_000, output_tokens=0, cost=None)
    above = Completion(text="ok", input_tokens=300_000, output_tokens=0, cost=None)
    f_below = _cost_footer("openai/gpt-6.1-sol-pro", below)
    f_above = _cost_footer("openai/gpt-6.1-sol-pro", above)
    assert f"{200_000 * 213.69686 / 1e6:.2f}₽" in f_below
    assert f"{300_000 * 213.69686 / 1e6 * 2:.2f}₽" in f_above


# ---------- формат стоимости: мелкие суммы не «0.00₽» ----------


def test_format_cost_keeps_sub_kopeck_amounts() -> None:
    """Регресс: кэш-хит на DeepSeek стоит тысячные, а `{:.2f}` давал 0.00₽.

    Пользователь видел бесплатный запрос, хотя деньги списывались.
    """
    from chat_bot.bot import _format_cost

    assert _format_cost(0.0004) == "0.0004₽"
    assert _format_cost(0.003) == "0.003₽"


def test_format_cost_normal_amounts_keep_two_decimals() -> None:
    from chat_bot.bot import _format_cost

    assert _format_cost(0.05) == "0.05₽"
    assert _format_cost(42.741372) == "42.74₽"


def test_format_cost_zero_is_zero() -> None:
    from chat_bot.bot import _format_cost

    assert _format_cost(0.0) == "0.00₽"


# ---------- источники web search ----------


def test_sources_footer_empty_without_sources() -> None:
    from chat_bot.bot import _sources_footer

    assert _sources_footer(()) == ""


def test_sources_footer_renders_links() -> None:
    from chat_bot.bot import _sources_footer

    footer = _sources_footer(({"url": "https://e.com", "title": "Заголовок"},))
    assert "Источники" in footer
    assert '<a href="https://e.com">Заголовок</a>' in footer


def test_sources_footer_escapes_provider_text() -> None:
    """Заголовок приходит от провайдера: `<` сломал бы HTML всего сообщения."""
    from chat_bot.bot import _sources_footer

    footer = _sources_footer(({"url": "https://e.com/?a=1&b=2", "title": "a<b>"},))
    assert "&lt;b&gt;" in footer
    assert "&amp;b=2" in footer


# ---------- рассуждения модели ----------


def test_reasoning_block_empty_when_no_reasoning() -> None:
    from chat_bot.bot import _reasoning_block

    assert _reasoning_block("") == ""
    assert _reasoning_block("   \n ") == ""


def test_reasoning_block_is_collapsed_and_escaped() -> None:
    """Свёрнутый блок: рассуждения бывают длиннее ответа."""
    from chat_bot.bot import _reasoning_block

    block = _reasoning_block("думаю про a < b")
    assert "expandable" in block
    assert "💭" in block
    assert "a &lt; b" in block
