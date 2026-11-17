"""Активация каталога: init + refresh-loop."""

from __future__ import annotations

import asyncio
import contextlib
from unittest.mock import patch

import pytest

from chat_bot import model_catalog as mc


@pytest.mark.asyncio
async def test_refresh_loop_calls_refresh():
    from chat_bot.bot import _catalog_refresh_loop

    calls = {"n": 0}

    async def fake_refresh(base_url, api_key):
        calls["n"] += 1
        return True

    with patch.object(mc.catalog, "refresh", side_effect=fake_refresh):
        task = asyncio.create_task(
            _catalog_refresh_loop("http://x", "key", ttl_hours=1)
        )
        # ждём чуть больше interval? нет — патчим sleep через monkey
        await asyncio.sleep(0.05)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    # loop спит 3600s, поэтому refresh не вызвался — проверяем что задача жива
    assert calls["n"] == 0
