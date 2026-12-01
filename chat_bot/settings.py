"""Настройки диалога одного пользователя (хранятся в сессии)."""

from __future__ import annotations

from dataclasses import dataclass

from chat_bot.models import ModelInfo

MAX_TOKENS_CHOICES: tuple[int, ...] = (1024, 2048, 4096, 8192, 16384)
KEEP_RECENT_CHOICES: tuple[int, ...] = (4, 6, 8)
SYSTEM_PROMPT_MAX_LEN = 4000


@dataclass
class UserSettings:
    model: str
    system: str = ""
    reasoning_effort: str = "low"
    verbosity: str = "medium"
    max_tokens: int = 8192
    compression_on: bool = True
    keep_recent: int = 6
    # Встроенный web search RouterAI. Действует только для моделей с
    # caps.web_search: у DeepSeek поиска нет вовсе, и тумблер там бесполезен.
    web_search: bool = False
    # Показывать текст рассуждений модели (chain-of-thought) под ответом.
    # Выключено по умолчанию: рассуждения бывают длиннее самого ответа и
    # занимают экран, а нужны не всегда.
    show_reasoning: bool = False

    def reset_to(self, defaults: UserSettings) -> None:
        self.model = defaults.model
        self.system = defaults.system
        self.reasoning_effort = defaults.reasoning_effort
        self.verbosity = defaults.verbosity
        self.max_tokens = defaults.max_tokens
        self.compression_on = defaults.compression_on
        self.keep_recent = defaults.keep_recent
        self.web_search = defaults.web_search
        self.show_reasoning = defaults.show_reasoning

    def clamp_to_model(self, model: ModelInfo) -> None:
        """Привести настройки в соответствие с возможностями модели.

        Вызывать в handler'е ПОСЛЕ смены `self.model`:
            settings.model = new_id
            settings.clamp_to_model(get_model(new_id))  # type: ignore[arg-type]

        Инвариант после вызова:
        - reasoning_effort валиден для caps.reasoning_levels (или "" если
          модель не поддерживает градацию reasoning);
        - max_tokens ∈ MAX_TOKENS_CHOICES и <= caps.max_output_tokens;
        - web_search выключен, если модель не умеет встроенный поиск
          (у DeepSeek его нет вовсе — провайдер вернул бы 400).
        """
        caps = model.capabilities
        if not caps.reasoning or not caps.reasoning_effort:
            self.reasoning_effort = ""
        elif self.reasoning_effort not in caps.reasoning_levels:
            self.reasoning_effort = caps.reasoning_levels[0]

        if not caps.web_search:
            self.web_search = False

        if not caps.verbosity:
            self.verbosity = ""
        elif self.verbosity not in caps.verbosity_levels:
            self.verbosity = "medium"

        valid = [v for v in MAX_TOKENS_CHOICES if v <= caps.max_output_tokens]
        if not valid:
            valid = [MAX_TOKENS_CHOICES[0]]
        if self.max_tokens not in valid:
            self.max_tokens = valid[-1]
