"""Тесты ModelCatalog: fallback, cache, parse API."""

from __future__ import annotations

import json
import time

import pytest

from chat_bot import model_catalog as mc
from chat_bot.models import MODELS


@pytest.fixture
def isolated_catalog(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    cat = mc.ModelCatalog()
    cat._cache_dir = tmp_path / "chat_bot"
    cat._cache_ttl_hours = 24
    return cat


def test_load_from_fallback(isolated_catalog):
    isolated_catalog.load_from_fallback()
    assert isolated_catalog.source == "fallback"
    assert len(isolated_catalog.all()) == len(MODELS)


def test_get_returns_modelinfo(isolated_catalog):
    isolated_catalog.load_from_fallback()
    first = next(iter(MODELS))
    m = isolated_catalog.get(first)
    assert m is not None
    assert m.id == first


def test_parse_one_derives_caps():
    cat = mc.ModelCatalog()
    raw = {
        "id": next(iter(MODELS)),
        "name": "x",
        "context_length": 1_000_000,
        "architecture": {"input_modalities": ["text", "image", "file"]},
        "supported_parameters": ["reasoning_effort", "tools"],
        "pricing": {"prompt": 1e-05, "completion": 5e-05},
        "pricing_units": {"prompt": "token", "completion": "token"},
    }
    m = cat._parse_one(raw)
    assert m.capabilities.vision is True
    assert m.capabilities.file_input is True
    assert m.capabilities.tools is True
    assert m.capabilities.reasoning_levels
    assert m.tier in ("fast", "balanced", "premium")


def test_load_from_cache_roundtrip(isolated_catalog):
    isolated_catalog.load_from_fallback()
    isolated_catalog._write_cache()
    fresh = mc.ModelCatalog()
    fresh._cache_dir = isolated_catalog._cache_dir
    fresh._cache_ttl_hours = 24
    assert fresh.load_from_cache() is True
    assert fresh.source == "cache"


def test_load_from_cache_version_mismatch(isolated_catalog):
    """Кэш чужой версии игнорируем: схема dict могла поменяться (как в agent-coder)."""
    isolated_catalog.load_from_fallback()
    isolated_catalog._write_cache()
    p = isolated_catalog.cache_path
    payload = json.loads(p.read_text(encoding="utf-8"))
    payload["_version"] = mc._CACHE_VERSION + 1
    p.write_text(json.dumps(payload), encoding="utf-8")
    fresh = mc.ModelCatalog()
    fresh._cache_dir = isolated_catalog._cache_dir
    fresh._cache_ttl_hours = 24
    assert fresh.load_from_cache() is False


def test_load_from_cache_missing_version(isolated_catalog):
    """Кэш без _version — тоже чужой формат."""
    isolated_catalog.load_from_fallback()
    isolated_catalog._write_cache()
    p = isolated_catalog.cache_path
    payload = json.loads(p.read_text(encoding="utf-8"))
    del payload["_version"]
    p.write_text(json.dumps(payload), encoding="utf-8")
    fresh = mc.ModelCatalog()
    fresh._cache_dir = isolated_catalog._cache_dir
    fresh._cache_ttl_hours = 24
    assert fresh.load_from_cache() is False


def test_load_from_cache_stale(isolated_catalog):
    isolated_catalog.load_from_fallback()
    isolated_catalog._write_cache()
    p = isolated_catalog.cache_path
    payload = json.loads(p.read_text(encoding="utf-8"))
    payload["_loaded_at"] = time.time() - 25 * 3600
    p.write_text(json.dumps(payload), encoding="utf-8")
    fresh = mc.ModelCatalog()
    fresh._cache_dir = isolated_catalog._cache_dir
    fresh._cache_ttl_hours = 24
    assert fresh.load_from_cache() is False


def test_parse_api_filters_to_fallback(isolated_catalog):
    known = next(iter(MODELS))
    data = {
        "data": [
            {
                "id": known,
                "name": "x",
                "context_length": 1000,
                "architecture": {"input_modalities": ["text"]},
                "supported_parameters": [],
                "pricing": {},
                "pricing_units": {},
            },
            {"id": "unknown/model", "name": "y"},
        ]
    }
    parsed = isolated_catalog._parse_api_response(data)
    assert known in parsed
    assert "unknown/model" not in parsed


def test_init_uses_explicit_cache_dir(tmp_path):
    """MODELS_CACHE_DIR перекрывает XDG-дефолт (в unit'е ~/.cache read-only)."""
    from chat_bot.config import Settings

    target = tmp_path / "custom"
    settings = Settings(
        bot_token="t", routerai_api_key="k", models_cache_dir=str(target)
    )
    cat = mc.ModelCatalog()
    cat.init(settings)
    assert cat._cache_dir == target


def test_init_falls_back_to_xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    from chat_bot.config import Settings

    cat = mc.ModelCatalog()
    cat.init(Settings(bot_token="t", routerai_api_key="k"))
    assert cat._cache_dir == tmp_path / "chat_bot"


def test_write_cache_then_load_roundtrip_in_custom_dir(tmp_path):
    """Сквозная проверка: запись в writable-каталог и чтение из него."""
    from chat_bot.config import Settings

    target = tmp_path / "cache"
    cat = mc.ModelCatalog()
    cat.init(
        Settings(bot_token="t", routerai_api_key="k", models_cache_dir=str(target))
    )
    cat.load_from_fallback()
    cat._write_cache()
    assert (target / "models.json").is_file()

    fresh = mc.ModelCatalog()
    fresh.init(
        Settings(bot_token="t", routerai_api_key="k", models_cache_dir=str(target))
    )
    assert fresh.source == "cache"


def test_write_cache_failure_logs_hint(tmp_path, caplog):
    """Неудачная запись — warning с подсказкой про MODELS_CACHE_DIR, без падения."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a dir", encoding="utf-8")

    cat = mc.ModelCatalog()
    cat._cache_dir = blocker / "chat_bot"
    with caplog.at_level("WARNING"):
        cat._write_cache()

    assert "model cache write failed" in caplog.text
    assert "MODELS_CACHE_DIR" in caplog.text
    assert not (blocker / "chat_bot").exists()
