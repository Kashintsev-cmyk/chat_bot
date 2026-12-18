"""Фоновые задачи: ссылка удерживается, падение попадает в лог."""

from __future__ import annotations

import asyncio
import logging

import pytest

from chat_bot import tasks


@pytest.mark.asyncio
async def test_spawn_keeps_reference_until_done() -> None:
    gate = asyncio.Event()

    async def work() -> str:
        await gate.wait()
        return "ok"

    task = tasks.spawn(work(), name="t-ref")
    assert task in tasks._background_tasks
    gate.set()
    assert await task == "ok"
    await asyncio.sleep(0)
    assert task not in tasks._background_tasks


@pytest.mark.asyncio
async def test_spawn_logs_failure(caplog: pytest.LogCaptureFixture) -> None:
    async def boom() -> None:
        raise RuntimeError("упала")

    with caplog.at_level(logging.ERROR, logger="chat_bot.tasks"):
        task = tasks.spawn(boom(), name="t-fail")
        with pytest.raises(RuntimeError):
            await task
        await asyncio.sleep(0)

    assert any("t-fail" in record.getMessage() for record in caplog.records)


@pytest.mark.asyncio
async def test_spawn_cancelled_task_is_not_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def forever() -> None:
        await asyncio.sleep(60)

    with caplog.at_level(logging.ERROR, logger="chat_bot.tasks"):
        task = tasks.spawn(forever(), name="t-cancel")
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)

    assert not caplog.records
    assert task not in tasks._background_tasks
