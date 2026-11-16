"""Каталог моделей."""

from __future__ import annotations

from chat_bot.models import MODEL_IDS, MODELS, get_model


def test_catalog_has_three_claude_55_models() -> None:
    assert MODEL_IDS == (
        "anthropic/claude-haiku-5.5",
        "anthropic/claude-sonnet-5.5",
        "anthropic/claude-opus-5.5",
    )
    assert len(MODELS) == 3


def test_ids_are_unique() -> None:
    assert len(set(MODEL_IDS)) == len(MODEL_IDS)


def test_get_model_known() -> None:
    model = get_model("anthropic/claude-opus-5.5")
    assert model is not None
    assert model.title == "Claude Opus 5.5"


def test_get_model_unknown() -> None:
    assert get_model("openai/gpt-4o") is None
