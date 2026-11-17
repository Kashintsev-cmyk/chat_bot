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
