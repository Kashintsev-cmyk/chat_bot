"""Проверка данных авторизации Telegram Login Widget."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from collections.abc import Mapping


def verify_telegram_login(
    data: Mapping[str, object],
    bot_token: str,
    *,
    now: int | None = None,
    max_age_seconds: int = 300,
) -> int | None:
    """Проверить подпись Telegram и вернуть ID пользователя либо None."""
    supplied_hash = data.get("hash")
    raw_user_id = data.get("id")
    raw_auth_date = data.get("auth_date")
    if (
        not isinstance(supplied_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", supplied_hash) is None
        or not isinstance(raw_user_id, (str, int))
    ):
        return None
    if isinstance(raw_user_id, bool):
        return None
    if not isinstance(raw_auth_date, (str, int)) or isinstance(raw_auth_date, bool):
        return None

    try:
        user_id = int(raw_user_id)
        auth_date = int(raw_auth_date)
    except ValueError:
        return None
    if user_id < 1:
        return None

    fields: list[str] = []
    for key, value in data.items():
        if key == "hash":
            continue
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            return None
        fields.append(f"{key}={value}")
    fields.sort()
    check_string = "\n".join(fields)

    secret_key = hashlib.sha256(bot_token.encode("utf-8")).digest()
    expected_hash = hmac.new(
        secret_key, check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected_hash, supplied_hash):
        return None

    current_time = int(time.time()) if now is None else now
    age = current_time - auth_date
    if age < -30 or age > max_age_seconds:
        return None

    return user_id
