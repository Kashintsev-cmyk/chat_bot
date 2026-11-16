# PLAN — chat_bot (capability-реестр + LLM-надёжность)

Источник правды по статусу. Обновлять при закрытии/открытии шага.
Стиль: docs/STYLE.md (v1) + docs/STYLE_EXAMPLES.md.
Последнее обновление: 2026-11-16.

## Сделано

### P0 — capability-реестр (закрыт)
- [x] P0.0 probe RouterAI (docs/capabilities.json) — 8 моделей, 5 reasoning levels
- [x] P0.1 models.py: ModelCapabilities + tier + long_context_threshold  (f6b7357)
- [x] P0.2 llm.py: build_request_kwargs(ModelInfo) + LLMError.retryable  (a0c1536)
- [x] P0.3 settings.py: clamp_to_model  (10df9ff)
- [x] P0.4 keyboards.py + bot.py: меню из caps + tier-секции  (2681b17)

## В работе

### P1.1 — триггер компрессии по токенам
- [x] should_compress() по long_context_threshold * 0.8
- [x] compress(long_context_threshold=...) kwarg
- [x] bot.py: _long_context_threshold(session)
- [x] старые тесты compress() → long_context_threshold=0 (bypass триггера)
- [x] коммит feat(compression)  (369fcd5)


### Меню (M0–M4a, закрыто)
- [x] M0: handler для CB_NOOP (tier-заголовки)  (a8cd6ba)
- [x] M1: tier-подменю моделей  (da03547)
- [x] M2a: verbosity — caps + settings + llm  (aad6b65)
- [x] M2b: UI verbosity  (ac67246)
- [x] M4a: /new /model /reasoning /verbosity /help + set_my_commands  (b46aa8f)

### Меню (открыто)
- [ ] M3: web_toggle заглушка + бейджи в settings_text
- [ ] M4b: inline «💰 Стоимость» + «🗜 Сжать сейчас» + Session.last_completion
- [ ] M5: cost в settings_text (зависит от M4b)

## Открыто

### P1.1b — PTL-retry на main LLM call (закрыт)
- [x] llm_retry.complete_with_ptl_retry: drop 20% + повтор до PTL_MAX_RETRIES
- [x] bot.py: _chat() через хелпер; отдельная ветка except ContextLengthError
- [x] compression.py: PTL_MAX_RETRIES / drop_oldest_rounds публичные
- [x] tests/test_llm_retry.py: 5 кейсов

### P1.2 — refresh_models() с TTL
ALLOWED_MODELS в .env + pull /v1/models TTL 1ч + non-blocking + fallback
на статический models.py (agent_coder/telegram/bot.py:95).

### P1.3 — session key (chat_id, user_id) + SQLite
Сейчас user_id → все группы делят историю. In-memory → рестарт = потеря.

### P1.4 — fallback-цепочка Opus→Sonnet→Haiku
При LLMError(retryable=True) после _with_retry — следующая модель, футер
«отвечено X».

### P0.5 — image + text-only модель
DeepSeek Pro не видит картинки. Отказ + кнопка switch на vision-модель
того же tier.


### Инфраструктура — todo для root

- [ ] Добавить `chat-bot` в `SERVICES` в `/usr/local/bin/botctl`:
      `sudo sed -i 's|^SERVICES="\(.*\)"$|SERVICES="\1 chat-bot"|' /usr/local/bin/botctl`
      Причина: `botuser` имеет `NOPASSWD: botctl *` и docker read-only, но не
      `sudo cp/sed/systemctl`. `chat-bot.service` живёт в systemd, но не в
      `botctl`. До этого — только `pkill -9 -f "python -m chat_bot"` (Restart=on-failure).

## Отложено

### P2 — web_search UI + tool-loop
Флаг web_search в caps уже есть. UI + handler tool-calls — новая
функциональность, не «настройка». Нужен loop как в agent/loop.py.

## Известные ограничения (probe 2026-11-16)

- Claude 5.5: RouterAI не репортит reasoning_tokens (всегда 0), cost не
  монотонен по effort на сложных задачах (Opus: low=0.398, xhigh=0.328).
  reasoning_effort работает (ping: 0.05→0.22), но cost — не индикатор.
- max_output_tokens=128_000 — placeholder, не верифицирован probe'ом.
- long_context_threshold=100_000 — placeholder, price-probe не сделан.
