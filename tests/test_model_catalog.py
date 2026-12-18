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


# ---------- /models/{id}/endpoints: точные capabilities и лимиты ----------


def _endpoint_payload(*endpoints: dict) -> dict:
    return {"data": {"endpoints": list(endpoints)}}


def test_endpoint_list_reads_nested_data() -> None:
    """`data` в ответе endpoints — объект с массивом `endpoints`, не массив."""
    cat = mc.ModelCatalog()
    payload = _endpoint_payload({"supported_parameters": ["tools"]})
    assert cat._endpoint_list(payload) == [{"supported_parameters": ["tools"]}]
    assert cat._endpoint_list({"data": [{"x": 1}]}) == []
    assert cat._endpoint_list(None) == []


def test_merge_endpoints_capabilities_use_intersection() -> None:
    """Балансировщик уводит на любой endpoint → поддержка = ПЕРЕСЕЧЕНИЕ.

    Это относится к tools и verbosity. reasoning_effort в пересечение НЕ входит:
    проба 2026-12-18 показала, что метаданные endpoints врут в обе стороны.
    """
    cat = mc.ModelCatalog()
    info = MODELS["anthropic/claude-haiku-5.5"]
    payload = _endpoint_payload(
        {"supported_parameters": ["tools", "reasoning_effort", "verbosity"]},
        {"supported_parameters": ["tools", "verbosity"]},
    )
    merged = cat._merge_endpoints(info, payload)
    assert merged.capabilities.tools is True
    assert merged.capabilities.reasoning_effort is True, "флаг из реестра, не endpoints"
    assert merged.capabilities.verbosity is True


def test_merge_endpoints_web_search_uses_union() -> None:
    """web_search — ОБЪЕДИНЕНИЕ: важен сам факт поиска, провайдера выберет роутер."""
    cat = mc.ModelCatalog()
    info = MODELS["deepseek/deepseek-v4.1-flash-1017"]
    payload = _endpoint_payload(
        {"supported_parameters": ["tools"]},
        {"supported_parameters": ["tools", "web_search_options"]},
    )
    merged = cat._merge_endpoints(info, payload)
    assert merged.capabilities.web_search is True


def test_merge_endpoints_keeps_reasoning_levels() -> None:
    """Градация и наличие reasoning — разные вещи: уровни не обнуляются."""
    cat = mc.ModelCatalog()
    info = MODELS["anthropic/claude-haiku-5.5"]
    merged = cat._merge_endpoints(
        info, _endpoint_payload({"supported_parameters": ["tools"]})
    )
    assert merged.capabilities.reasoning is True
    assert merged.capabilities.reasoning_effort is True
    assert merged.capabilities.reasoning_grading is True


def test_merge_endpoints_does_not_enable_reasoning_effort_from_endpoints() -> None:
    """Endpoints заявляют параметр у Gemini, но он не применяется (проба)."""
    cat = mc.ModelCatalog()
    info = MODELS["google/gemini-4-neon"]
    merged = cat._merge_endpoints(
        info, _endpoint_payload({"supported_parameters": ["reasoning_effort"]})
    )
    assert merged.capabilities.reasoning_effort is False
    assert merged.capabilities.reasoning_grading is False


def test_merge_endpoints_reads_provider_limits() -> None:
    """max_prompt_tokens меньше окна: у gpt-6* 922K при context 1.05M."""
    cat = mc.ModelCatalog()
    info = MODELS["openai/gpt-6-luna"]
    payload = _endpoint_payload(
        {"supported_parameters": ["tools"], "max_prompt_tokens": 922_000},
        {"supported_parameters": ["tools"], "max_prompt_tokens": 980_000},
    )
    merged = cat._merge_endpoints(info, payload)
    # min по провайдерам: считать надо по самому строгому.
    assert merged.capabilities.max_prompt_tokens == 922_000


def test_merge_endpoints_empty_payload_keeps_model() -> None:
    """Недоступность endpoints не должна ломать каталог (graceful failure)."""
    cat = mc.ModelCatalog()
    info = MODELS["anthropic/claude-haiku-5.5"]
    assert cat._merge_endpoints(info, {}) is info
    assert cat._merge_endpoints(info, {"data": {}}) is info


def test_cache_roundtrip_preserves_new_capability_fields(tmp_path) -> None:
    """Новые поля проходят через кэш, иначе теряются между рестартами."""
    cat = mc.ModelCatalog()
    cat._cache_dir = tmp_path / "chat_bot"
    cat._cache_ttl_hours = 24
    cat.load_from_fallback()
    cat._write_cache()

    fresh = mc.ModelCatalog()
    fresh._cache_dir = cat._cache_dir
    fresh._cache_ttl_hours = 24
    assert fresh.load_from_cache() is True

    gemini = fresh.get("google/gemini-4-neon")
    deepseek = fresh.get("deepseek/deepseek-v4.1-flash-1017")
    assert gemini is not None and deepseek is not None
    assert gemini.capabilities.reasoning_effort is False
    assert deepseek.capabilities.reasoning_effort is True
    assert deepseek.capabilities.reasoning_levels[0] == "none"


def test_parse_one_keeps_verbosity_levels_from_registry() -> None:
    """`/models` не отдаёт уровни verbosity — они должны прийти из реестра.

    Регресс: без переноса `verbosity_levels` при каждом успешном обновлении
    каталога из API кнопка Verbosity пропадала, и `_merge_endpoints` нечего
    было восстанавливать (там уровни берутся из `info.capabilities`).
    """
    known = "anthropic/claude-haiku-5.5"
    cat = mc.ModelCatalog()
    parsed = cat._parse_one(
        {
            "id": known,
            "name": "x",
            "context_length": 1_000_000,
            "architecture": {"input_modalities": ["text", "image"]},
            "supported_parameters": ["tools"],
            "pricing": {"prompt": 1e-05},
            "pricing_units": {"prompt": "token"},
        }
    )
    assert (
        parsed.capabilities.verbosity_levels
        == MODELS[known].capabilities.verbosity_levels
    )
    assert parsed.capabilities.verbosity is True


def test_merge_endpoints_drops_verbosity_when_no_provider_supports_it() -> None:
    """Ни один endpoint не принимает verbosity → уровней нет, кнопки нет."""
    cat = mc.ModelCatalog()
    info = MODELS["anthropic/claude-haiku-5.5"]
    merged = cat._merge_endpoints(
        info, _endpoint_payload({"supported_parameters": ["tools"]})
    )
    assert merged.capabilities.verbosity_levels == ()
    assert merged.capabilities.verbosity is False


def test_cache_from_previous_version_is_ignored(tmp_path) -> None:
    """Кэш со старыми reasoning-флагами (из endpoints) не должен подхватываться."""
    import json

    cat = mc.ModelCatalog()
    cat._cache_dir = tmp_path / "chat_bot"
    cat._cache_ttl_hours = 24
    cat.load_from_fallback()
    cat._write_cache()
    payload = json.loads(cat.cache_path.read_text(encoding="utf-8"))
    payload["_version"] = 3
    cat.cache_path.write_text(json.dumps(payload), encoding="utf-8")

    fresh = mc.ModelCatalog()
    fresh._cache_dir = cat._cache_dir
    fresh._cache_ttl_hours = 24
    assert fresh.load_from_cache() is False


def test_parse_one_keeps_registry_levels_even_if_api_hides_reasoning_effort() -> None:
    """Luna: /models не заявляет reasoning_effort, но уровни и `none` — из реестра."""
    cat = mc.ModelCatalog()
    info = cat._parse_one(
        {
            "id": "openai/gpt-6-luna",
            "architecture": {"input_modalities": ["text"]},
            "supported_parameters": ["tools", "reasoning"],
            "pricing": {"prompt": "0.000001"},
        }
    )
    assert (
        info.capabilities.reasoning_levels
        == MODELS["openai/gpt-6-luna"].capabilities.reasoning_levels
    )
    assert info.capabilities.reasoning_effort is True
