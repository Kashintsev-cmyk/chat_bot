"""Entry point: python -m chat_bot."""

from __future__ import annotations

import asyncio
import logging

from dotenv import load_dotenv

from chat_bot.bot import run_bot
from chat_bot.config import Settings


def main() -> None:
    load_dotenv()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        raise SystemExit(f"Ошибка конфигурации: {exc}") from exc
    try:
        asyncio.run(run_bot(settings))
    except (KeyboardInterrupt, SystemExit):
        print("\nОстановлено")


if __name__ == "__main__":
    main()
