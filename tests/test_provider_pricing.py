"""B7: цена и окна «время суток» берутся у ФАКТИЧЕСКОГО провайдера ответа.

RouterAI отдаёт цену в ``/models`` от одного провайдера, а окна ``time-of-day``
принадлежат конкретному (BytePlus/Alibaba/...). Из-за этого множитель окна
нельзя применить к чужой базе: ``_tod_factors`` возвращает 1.0, тариф спит.
Здесь зафиксировано, что при известном провайдере берётся ЕГО ставка, а окна
сверяются с ЕГО базой.

Числа — живой probe 2026-11-22 (deepseek/deepseek-v4.1-flash-1017):
BytePlus in=35.26 out=141.04 cache=0.7052, Alibaba in=10.578 out=42.31.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from chat_bot.llm import _extract_provider
from chat_bot.model_catalog import ModelCatalog, _model_to_dict, _modelinfo_from_dict
from chat_bot.models import ModelCapabilities, ModelInfo
from chat_bot.pricing import TARIFFS, _provider_rate, _tod_factors, estimate_cost

DEEPSEEK = "deepseek/deepseek-v4.1-flash-1017"
BYTEPLUS_IN = 35.26
BYTEPLUS_OUT = 141.04
BYTEPLUS_CACHE = 0.7052
ALIBABA_IN = 10.578
ALIBABA_OUT = 42.31

SATURDAY = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
SUNDAY = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
MONDAY_0030 = datetime(2026, 11, 23, 0, 30, tzinfo=UTC)
MONDAY_0300 = datetime(2026, 11, 23, 3, 0, tzinfo=UTC)


def _windows() -> tuple[
    tuple[tuple[str, ...] | None, int, int, float, float, float], ...
]:
    """Окна в формате ModelInfo.tod_windows (как их строит _extract_tod)."""
    weekend = ("saturday", "sunday")
    return (
        (weekend, 0, 24, 0.5, 0.5, BYTEPLUS_IN),
        (("monday",), 0, 1, 0.5, 0.5, BYTEPLUS_IN),
        (("monday",), 1, 4, 1.0, 1.0, BYTEPLUS_IN),
    )


def _model(*, prices: dict | None = None, windows: tuple = ()) -> ModelInfo:
    return ModelInfo(
        id=DEEPSEEK,
        title="DeepSeek Flash",
        description="тест",
        tier="fast",
        capabilities=ModelCapabilities(),
        provider_prices=(
            {
                "BytePlus": (BYTEPLUS_IN, BYTEPLUS_OUT, BYTEPLUS_CACHE),
                "Alibaba": (ALIBABA_IN, ALIBABA_OUT, 0.0),
            }
            if prices is None
            else prices
        ),
        tod_windows=windows,
    )


@pytest.fixture()
def deepseek(monkeypatch):
    from chat_bot.model_catalog import catalog

    model = _model(windows=_windows())
    monkeypatch.setitem(catalog._models, DEEPSEEK, model)
    return model


# --- поля ModelInfo --------------------------------------------------------


def test_modelinfo_has_empty_provider_prices_by_default() -> None:
    """Дефолты обязаны быть пустыми: без endpoints провайдерских ставок нет."""
    info = ModelInfo("x", "X", "", "fast", ModelCapabilities())
    assert info.provider_prices == {}
    assert info.tod_windows == ()


# --- разбор endpoints ------------------------------------------------------


def test_extract_provider_prices_from_endpoints() -> None:
    eps = [
        {
            "provider_name": "BytePlus",
            "pricing": {
                "prompt": 3.526e-05,
                "completion": 1.4104e-04,
                "input_cache_read": 7.052e-07,
            },
        },
        {"provider_name": "NoPrice", "pricing": {}},
        {"provider_name": "", "pricing": {"prompt": 1e-05}},
    ]
    prices = ModelCatalog._extract_provider_prices(eps)
    assert set(prices) == {"BytePlus"}
    assert prices["BytePlus"] == pytest.approx(
        (BYTEPLUS_IN, BYTEPLUS_OUT, BYTEPLUS_CACHE)
    )


def test_extract_tod_keeps_base_of_own_provider() -> None:
    """База едет вместе с окном: применить её к чужой ставке нельзя."""
    eps = [
        {
            "provider_name": "BytePlus",
            "pricing": {"prompt": 3.526e-05, "completion": 1.4104e-04},
            "variable_pricings": [
                {
                    "type": "time-of-day",
                    "utc_start": 0,
                    "utc_end": 0,
                    "prompt": 1.763e-05,
                    "completion": 7.052e-05,
                },
                {"type": "prompt-threshold", "utc_start": 0, "utc_end": 0},
            ],
        }
    ]
    windows = ModelCatalog._extract_tod(eps)
    assert len(windows) == 1
    days, h_from, h_to, in_f, out_f, base = windows[0]
    assert days is None
    assert (h_from, h_to) == (0, 24)
    assert in_f == pytest.approx(0.5)
    assert out_f == pytest.approx(0.5)
    assert base == pytest.approx(BYTEPLUS_IN)


# --- провайдер из ответа ---------------------------------------------------


@pytest.mark.parametrize(
    "response, expected",
    [
        (SimpleNamespace(provider="BytePlus"), "BytePlus"),
        (SimpleNamespace(provider=" BytePlus "), "BytePlus"),
        (SimpleNamespace(provider_name="Alibaba"), "Alibaba"),
        (SimpleNamespace(model_extra={"provider": "Together"}), "Together"),
        (SimpleNamespace(provider=""), ""),
        (SimpleNamespace(), ""),
        (SimpleNamespace(provider=123), ""),
    ],
)
def test_extract_provider(response, expected) -> None:
    assert _extract_provider(response) == expected


# --- ставки и окна ---------------------------------------------------------


def test_provider_rate_known_and_unknown(deepseek) -> None:
    assert _provider_rate(deepseek, "BytePlus") == pytest.approx(
        (BYTEPLUS_IN, BYTEPLUS_OUT, BYTEPLUS_CACHE)
    )
    assert _provider_rate(deepseek, "Nobody") is None
    assert _provider_rate(deepseek, "") is None


def test_tod_factor_uses_provider_base(deepseek) -> None:
    """Суббота ×0.5 от базы BytePlus — раньше база не совпадала и было 1.0."""
    assert _tod_factors(deepseek, SATURDAY, provider="BytePlus") == pytest.approx(
        (0.5, 0.5)
    )
    assert _tod_factors(deepseek, MONDAY_0300, provider="BytePlus") == pytest.approx(
        (1.0, 1.0)
    )
    assert _tod_factors(deepseek, MONDAY_0030, provider="BytePlus") == pytest.approx(
        (0.5, 0.5)
    )


def test_tod_factor_without_provider_keeps_flat_price(deepseek) -> None:
    """Без провайдера база окна не совпадает с /models → множитель 1.0."""
    assert _tod_factors(deepseek, SUNDAY, provider="") == pytest.approx((1.0, 1.0))


# --- estimate_cost ---------------------------------------------------------


def test_estimate_cost_uses_provider_rate(deepseek) -> None:
    cost = estimate_cost(DEEPSEEK, 1_000_000, 0, provider="BytePlus", when=MONDAY_0300)
    assert cost == pytest.approx(BYTEPLUS_IN)


def test_estimate_cost_applies_tod_on_weekend(deepseek) -> None:
    cost = estimate_cost(DEEPSEEK, 1_000_000, 0, provider="BytePlus", when=SUNDAY)
    assert cost == pytest.approx(BYTEPLUS_IN * 0.5)


def test_estimate_cost_tod_scales_output_too(deepseek) -> None:
    cost = estimate_cost(DEEPSEEK, 0, 1_000_000, provider="BytePlus", when=SUNDAY)
    assert cost == pytest.approx(BYTEPLUS_OUT * 0.5)


def test_estimate_cost_uses_provider_cache_read_price(deepseek) -> None:
    cost = estimate_cost(
        DEEPSEEK,
        1_000_000,
        0,
        provider="BytePlus",
        cache_read_tokens=1_000_000,
        when=MONDAY_0300,
    )
    assert cost == pytest.approx(BYTEPLUS_CACHE)


def test_estimate_cost_without_provider_uses_tariffs(deepseek) -> None:
    """Обратная совместимость: пустой провайдер = прежняя цена из /models."""
    cost = estimate_cost(DEEPSEEK, 1_000_000, 0, when=MONDAY_0300)
    assert cost == pytest.approx(TARIFFS[DEEPSEEK].input_price)


def test_estimate_cost_unknown_provider_falls_back_to_tariffs(deepseek) -> None:
    cost = estimate_cost(DEEPSEEK, 1_000_000, 0, provider="Nobody", when=MONDAY_0300)
    assert cost == pytest.approx(TARIFFS[DEEPSEEK].input_price)


def test_estimate_cost_unknown_model_is_none() -> None:
    assert estimate_cost("nope/unknown", 10, 10, provider="BytePlus") is None


# --- кэш каталога ----------------------------------------------------------


def test_cache_roundtrip_keeps_provider_prices_and_windows() -> None:
    model = _model(windows=_windows())
    restored = _modelinfo_from_dict(_model_to_dict(model))
    assert restored.provider_prices == model.provider_prices
    assert restored.tod_windows == model.tod_windows
