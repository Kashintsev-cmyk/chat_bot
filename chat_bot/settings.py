"""Настройки диалога одного пользователя (хранятся в сессии)."""

from __future__ import annotations

from dataclasses import dataclass

from chat_bot.models import REASONING_OFF

MAX_TOKENS_CHOICES: tuple[int, ...] = (1024, 2048, 4096, 8192, 16384)
KEEP_RECENT_CHOICES: tuple[int, ...] = (4, 6, 8)
SYSTEM_PROMPT_MAX_LEN = 4000


@dataclass
class UserSettings:
    model: str
    system: str = ""
    reasoning_effort: str = REASONING_OFF
    max_tokens: int = 4096
    compression_on: bool = True
    keep_recent: int = 6

    def reset_to(self, defaults: UserSettings) -> None:
        self.model = defaults.model
        self.system = defaults.system
        self.reasoning_effort = defaults.reasoning_effort
        self.max_tokens = defaults.max_tokens
        self.compression_on = defaults.compression_on
        self.keep_recent = defaults.keep_recent
