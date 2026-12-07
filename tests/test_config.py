"""Загрузка настроек из окружения."""

from __future__ import annotations

import pytest

from chat_bot.config import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    Settings,
    web_search_engine_for_model,
)

BASE_ENV = {"BOT_TOKEN": "123:abc", "ROUTERAI_API_KEY": "key"}


def test_defaults() -> None:
    settings = Settings.from_env(BASE_ENV)
    assert settings.bot_token == "123:abc"
    assert settings.routerai_api_key == "key"
    assert settings.routerai_base_url == DEFAULT_BASE_URL
    assert settings.default_model == DEFAULT_MODEL
    assert settings.max_history == 0
    assert settings.allowed_user_ids == frozenset()
    assert settings.debug_file_access is False
    assert settings.debug_file_root == ""
    assert settings.debug_file_user_id is None


def test_debug_file_access_requires_one_positive_telegram_id() -> None:
    settings = Settings.from_env(
        {
            **BASE_ENV,
            "DEBUG_FILE_ACCESS": "yes",
            "DEBUG_FILE_ROOT": " /home/botuser/bots/chat_bot ",
            "DEBUG_FILE_USER_ID": " 201821839 ",
        }
    )
    assert settings.debug_file_access is True
    assert settings.debug_file_root == "/home/botuser/bots/chat_bot"
    assert settings.debug_file_user_id == 201821839


def test_debug_file_access_requires_valid_root() -> None:
    for root in ("", "relative/path", "/home/botuser/bots/../other"):
        with pytest.raises(ValueError, match="DEBUG_FILE_ROOT"):
            Settings.from_env(
                {
                    **BASE_ENV,
                    "DEBUG_FILE_ACCESS": "1",
                    "DEBUG_FILE_USER_ID": "123",
                    "DEBUG_FILE_ROOT": root,
                }
            )


def test_debug_file_access_requires_user_id() -> None:
    with pytest.raises(ValueError, match="DEBUG_FILE_USER_ID"):
        Settings.from_env(
            {
                **BASE_ENV,
                "DEBUG_FILE_ACCESS": "1",
                "DEBUG_FILE_ROOT": "/home/botuser/bots/chat_bot",
            }
        )


def test_debug_file_access_rejects_invalid_flag_or_user_id() -> None:
    with pytest.raises(ValueError, match="DEBUG_FILE_ACCESS"):
        Settings.from_env({**BASE_ENV, "DEBUG_FILE_ACCESS": "sometimes"})
    with pytest.raises(ValueError, match="DEBUG_FILE_USER_ID"):
        Settings.from_env(
            {
                **BASE_ENV,
                "DEBUG_FILE_ACCESS": "1",
                "DEBUG_FILE_ROOT": "/home/botuser/bots/chat_bot",
                "DEBUG_FILE_USER_ID": "0",
            }
        )


def test_legacy_model_ids_are_canonicalized_from_env() -> None:
    settings = Settings.from_env(
        {
            **BASE_ENV,
            "DEFAULT_MODEL": "openai/gpt-6-luna-pro",
        }
    )
    assert settings.default_model == "openai/gpt-6-luna"


def test_missing_required_vars() -> None:
    with pytest.raises(ValueError, match="BOT_TOKEN"):
        Settings.from_env({"ROUTERAI_API_KEY": "key"})
    with pytest.raises(ValueError, match="ROUTERAI_API_KEY"):
        Settings.from_env({"BOT_TOKEN": "t"})


def test_unknown_default_model_rejected() -> None:
    env = {**BASE_ENV, "DEFAULT_MODEL": "openai/gpt-4o"}
    with pytest.raises(ValueError, match="DEFAULT_MODEL"):
        Settings.from_env(env)


def test_allowed_user_ids_parsed() -> None:
    env = {**BASE_ENV, "ALLOWED_USER_IDS": " 1, 2 ,,3 "}
    settings = Settings.from_env(env)
    assert settings.allowed_user_ids == frozenset({1, 2, 3})


def test_allowed_user_ids_invalid() -> None:
    env = {**BASE_ENV, "ALLOWED_USER_IDS": "1,abc"}
    with pytest.raises(ValueError, match="ALLOWED_USER_IDS"):
        Settings.from_env(env)


def test_max_history_zero_disables_message_limit() -> None:
    settings = Settings.from_env({**BASE_ENV, "MAX_HISTORY": "0"})
    assert settings.max_history == 0


def test_max_history_must_not_be_negative() -> None:
    env = {**BASE_ENV, "MAX_HISTORY": "-1"}
    with pytest.raises(ValueError, match="MAX_HISTORY"):
        Settings.from_env(env)


def test_max_history_not_int() -> None:
    env = {**BASE_ENV, "MAX_HISTORY": "many"}
    with pytest.raises(ValueError, match="MAX_HISTORY"):
        Settings.from_env(env)


def test_compression_defaults_and_toggle() -> None:
    settings = Settings.from_env(BASE_ENV)
    assert settings.default_compression_on is True
    off = Settings.from_env({**BASE_ENV, "COMPRESSION_ON": "0"})
    assert off.default_compression_on is False


def test_legacy_summary_model_env_is_ignored() -> None:
    settings = Settings.from_env({**BASE_ENV, "SUMMARY_MODEL": "openai/gpt-4o"})
    assert not hasattr(settings, "summary_model")


def test_session_db_defaults_to_empty() -> None:
    """Пусто = персиста нет: история живёт только в памяти процесса."""
    assert Settings.from_env(BASE_ENV).session_db == ""


def test_session_db_parsed_from_env() -> None:
    env = {**BASE_ENV, "SESSION_DB": "  /var/lib/chat-bot/sessions.db  "}
    assert Settings.from_env(env).session_db == "/var/lib/chat-bot/sessions.db"


def test_models_cache_dir_defaults_to_empty() -> None:
    """Пусто = XDG-дефолт; в unit'е путь задаётся явно (ProtectHome=read-only)."""
    assert Settings.from_env(BASE_ENV).models_cache_dir == ""


def test_models_cache_dir_parsed_from_env() -> None:
    env = {**BASE_ENV, "MODELS_CACHE_DIR": "  /var/cache/chat-bot  "}
    assert Settings.from_env(env).models_cache_dir == "/var/cache/chat-bot"


def test_models_cache_ttl_must_be_positive() -> None:
    with pytest.raises(ValueError, match="MODELS_CACHE_TTL"):
        Settings.from_env({**BASE_ENV, "MODELS_CACHE_TTL": "0"})
    with pytest.raises(ValueError, match="MODELS_CACHE_TTL"):
        Settings.from_env({**BASE_ENV, "MODELS_CACHE_TTL": "24h"})


def test_web_search_engine_defaults_follow_model_family() -> None:
    expected = {
        "deepseek/deepseek-v4.1-flash-1017": None,
        "anthropic/claude-haiku-5.5": "exa",
        "openai/gpt-6-luna": "native",
        "deepseek/deepseek-v4-pro-0813": None,
        "openai/gpt-6.1-terra": "native",
        "anthropic/claude-sonnet-5.5": "exa",
        "openai/gpt-6.1-sol": "native",
        "anthropic/claude-opus-5.5": "exa",
    }
    for model_id, engine in expected.items():
        assert web_search_engine_for_model(model_id) == engine


def test_web_search_engine_unknown_model_returns_none() -> None:
    assert web_search_engine_for_model("unknown/model") is None


def test_web_access_requires_username_secret_and_allowlist() -> None:
    settings = Settings.from_env(
        {
            **BASE_ENV,
            "WEB_BOT_USERNAME": "@thisis_chat_bot",
            "WEB_SESSION_SECRET": "test-secret",
            "ALLOWED_USER_IDS": "101,202",
        }
    )

    assert settings.web_bot_username == "thisis_chat_bot"
    assert settings.web_session_secret == "test-secret"
    assert settings.web_enabled is True


def test_web_access_is_disabled_without_allowlist() -> None:
    settings = Settings.from_env(
        {
            **BASE_ENV,
            "WEB_BOT_USERNAME": "thisis_chat_bot",
            "WEB_SESSION_SECRET": "test-secret",
            "ALLOWED_USER_IDS": "",
        }
    )

    assert settings.web_enabled is False
