"""Проверки подписи Telegram Login Widget."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

import pytest

from chat_bot.web_auth import verify_telegram_login

BOT_TOKEN = "123456:secret-token"


def _signed_data(**values: str | int) -> dict[str, str | int]:
    fields = [f"{key}={value}" for key, value in sorted(values.items())]
    check_string = "\n".join(fields)
    secret_key = hashlib.sha256(BOT_TOKEN.encode()).digest()
    signature = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
    return {**values, "hash": signature}


def test_valid_login_returns_user_id() -> None:
    data = _signed_data(id=12345, auth_date=1_700_000_000, first_name="Иван")

    assert verify_telegram_login(data, BOT_TOKEN, now=1_700_000_100) == 12345


def test_tampered_login_data_is_rejected() -> None:
    data = _signed_data(id=12345, auth_date=1_700_000_000, first_name="Иван")
    data["first_name"] = "Другой"

    assert verify_telegram_login(data, BOT_TOKEN, now=1_700_000_100) is None


def test_wrong_bot_token_is_rejected() -> None:
    data = _signed_data(id=12345, auth_date=1_700_000_000)

    assert verify_telegram_login(data, "987654:other-token", now=1_700_000_100) is None


@pytest.mark.parametrize(
    ("auth_date", "now"),
    [
        (1_700_000_000, 1_700_000_301),
        (1_700_000_100, 1_700_000_000),
    ],
)
def test_stale_or_future_login_is_rejected(auth_date: int, now: int) -> None:
    data = _signed_data(id=12345, auth_date=auth_date)

    assert verify_telegram_login(data, BOT_TOKEN, now=now) is None


def test_invalid_user_id_is_rejected() -> None:
    data = _signed_data(id=0, auth_date=1_700_000_000)

    assert verify_telegram_login(data, BOT_TOKEN, now=1_700_000_100) is None


def test_non_scalar_data_is_rejected() -> None:
    data: dict[str, Any] = _signed_data(id=12345, auth_date=1_700_000_000)
    data["extra"] = {"unexpected": "value"}
    assert verify_telegram_login(data, BOT_TOKEN, now=1_700_000_100) is None


def test_malformed_hash_is_rejected() -> None:
    data = _signed_data(id=12345, auth_date=1_700_000_000)
    data["hash"] = "не-хеш"

    assert verify_telegram_login(data, BOT_TOKEN, now=1_700_000_100) is None
