"""Entry point: python -m chat_bot."""

from __future__ import annotations

import asyncio
import logging

from dotenv import load_dotenv

from chat_bot.bot import run_bot
from chat_bot.config import Settings
from chat_bot.model_catalog import catalog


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
        catalog.init(settings)
        try:
            asyncio.run(
                catalog.refresh(
                    settings.routerai_base_url,
                    settings.routerai_api_key,
                )
            )
        except Exception as exc:  # noqa: BLE001 — старт важнее
            logging.getLogger(__name__).warning(
                "catalog refresh on startup failed: %s", exc
            )

        asyncio.run(run_bot(settings))
    except (KeyboardInterrupt, SystemExit):
        print("\nОстановлено")


if __name__ == "__main__":
    main()
