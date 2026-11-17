"""M4a: slash-команды и Telegram-меню (set_my_commands) согласованы."""

from __future__ import annotations

import re
from pathlib import Path

BOT_PY = Path(__file__).resolve().parent.parent / "chat_bot" / "bot.py"


def _bot_source() -> str:
    return BOT_PY.read_text(encoding="utf-8")


def test_all_commands_have_handlers() -> None:
    """Каждая команда из set_my_commands имеет @router.message(Command(...))."""
    src = _bot_source()
    # Все command="..." в set_my_commands
    registered = set(re.findall(r'BotCommand\(command="([a-z_]+)"', src))
    # Все Command("...") в handlers
    handled = set(re.findall(r'@router\.message\(Command\("([a-z_]+)"\)', src))
    # /start обрабатывается через CommandStart() — не через Command("start")
    if "CommandStart" in src:
        handled.add("start")
    missing = registered - handled
    assert not missing, f"нет handler'ов для команд: {missing}"
    # Обратное — handler есть, а в меню нет
    extra = handled - registered
    assert not extra, f"handler'ы без регистрации в set_my_commands: {extra}"


def test_new_commands_present() -> None:
    src = _bot_source()
    for cmd in (
        "new",
        "model",
        "reasoning",
        "verbosity",
        "help",
        "settings",
        "reset",
        "delete",
    ):
        assert f'Command("{cmd}")' in src, f"нет Command({cmd!r})"
        assert f'command="{cmd}"' in src, f"нет BotCommand({cmd!r})"
