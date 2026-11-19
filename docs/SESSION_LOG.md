# Session log — 2026-11-17

## Что сделано

### chat_bot
- Приведён к project_standard (docs/STYLE.md, AGENTS.md, CI mypy, lock).
- P0 (capability registry) закрыт: модели с caps (vision/file/tools/
  web_search/context_window), reasoning-фильтр в llm.py, retryable LLMError,
  clamp в settings, tier-UI, session key by chat_id, topic sessions.
- docs/STYLE.md выровнен с реальным unit-именем (chat-bot.service).

### agent-coder
- Удалены мёртвые/неполные модели из _FALLBACK_CATALOG:
  deepseek-r1 (503), gpt-5.6-luna (ctx=0, prices=0), mimo-v2.6-flash
  (prices=0), gpt-5-nano/gpt-5.4/gpt-5.4-mini/gemini-3.5-flash (TODO).
- Починены caps/prices у haiku-4.5, sonnet-4.6, gpt-6.1-sol по probe
  /v1/models (2026-11-16).
- tests/test_catalog_freshness.py — no stray / no zero ctx+prices / no TODO.
- tests/test_router.py decouple от deepseek-r1.
- Коммит: c3a317a.

## Probe-факты (RouterAI, 2026-11-16)

- Claude 5.5: reasoning_effort принимает low..max (все 5), reasoning_tokens
  в usage не репортится (0), cost растёт по effort.
- GPT-6*: reasoning_tokens репортится (Luna-Pro 65, Terra-Pro 26), seed
  поддерживается.
- DeepSeek v4: полный sampling, v4-pro = text-only (без vision/file).
- deepseek-r1: 503 No available providers.

## Открыто (следующая сессия)

- P1: PTL-retry, fallback-цепочка моделей (Opus→Sonnet→Haiku),
  суточный ₽-лимит на пользователя.
- P1: model_catalog.py (API+TTL) — сейчас models.py статический.
- P2: streaming SSE, web_search tool-loop.
- agent-coder: mypy pre-existing 24 errors (loop.py, __main__.py).

## Дополнение 2026-11-17 (вечер)

### chat_bot: model_catalog.py (P1)
- 78d2be9 feat(chat_bot): API-driven model catalog with TTL cache
  ModelCatalog (fallback → cache → api) через AsyncOpenAI,
  tier деривится по pricing.prompt (fast ≤15, balanced ≤200, premium >200).
  MODELS_CACHE_TTL=24ч, ~/.cache/chat_bot/models.json, unit ReadWritePaths.
- 230389c feat(chat_bot): activate model catalog on startup
  catalog.init+refresh в __main__.py (ошибка API не блокирует старт),
  _catalog_refresh_loop в bot.py через asyncio.create_task.
- tests: test_model_catalog.py (6), test_catalog_refresh.py (1).

### Закрыто (было в открытых)
- PTL-retry — уже реализован (llm_retry.py + compression.py),
  проверено, патч не требовался.
- P1.1 model_catalog.py — сделано (78d2be9 + 230389c).

### Осталось (следующая сессия)
- P1: fallback-цепочка моделей (Opus→Sonnet→Haiku на 429).
- P1: суточный ₽-лимит на пользователя.
- P2: streaming SSE, web_search tool-loop.

## Дополнение 2026-11-19 — надёжность сжатия, кэш-метрики

### chat_bot
- `chat_bot/history_archive.py` (новый) — JSONL-архив выброшенных при сжатии
  сообщений: `<каталог SESSION_DB>/archive/<chat_id>-<session_id>.jsonl`,
  только дописывание. `archive_dir`/`archive_path`/`append_messages`/`load`/
  `delete`; все OSError ловятся и логируются — сжатие от архива не зависит.
- `compression.py`:
  - `Archiver` + `archive=` kwarg в `compress()`; `_archive_old()` отдаёт
    выброшенную часть, исходный `old` запоминается до PTL-урезаний — в архив
    идёт полный текст.
  - `summary_model_problem()` + `SUMMARY_MIN_CONTEXT_RATIO=1.25`: окно
    суммаризатора должно быть ≥1.25× порога сжатия, иначе живое сжатие
    упирается в context-length (видно только в рантайме).
- `bot.py`: `_archive_dir` из `SESSION_DB`, archive-колбэк в `_maybe_compress`,
  `_forget_archive` при `/reset`, `/new` и удалении сессии; стартовый warning
  `summary_model_problem()`.
- `llm.py`: `Completion.cache_write_tokens`, `_read_usage` → 6 значений
  (cache_write из `prompt_tokens_details.cache_write_tokens`). Футер:
  `[· write N]` при `> 0`.
- `model_catalog.py`: `load_from_cache` проверяет `_version`, тип `_loaded_at`
  и что `models` — словарь; битый кэш игнорируется с warning'ом вместо
  падения.
- `storage.py`: `_non_negative_int()` санитайзер `last_input_tokens` /
  `last_estimate_tokens` при `restore` (bool и мусор из payload → 0).
- Тесты: `tests/test_history_archive.py` (20) + дополнения в
  `test_compression.py`, `test_footer.py`, `test_llm_errors.py`,
  `test_model_catalog.py`, `test_storage.py`.
- Проверки: ruff, ruff format, mypy, pytest — 359 passed.

### Probe-факт по кэшу (RouterAI)
- `prompt_tokens_details` содержит и `cached_tokens`, и `cache_write_tokens`.
  Первый запрос диалога: `cache_write > 0`, `cached = 0`. Второй — наоборот.
  Футер показывает оба поля, чтобы было видно, прогрет ли префикс.

## Дополнение 2026-11-19 (2) — кэш каталога моделей: EROFS в песочнице

### Симптом
- На каждом старте (и раз в `MODELS_CACHE_TTL` ч):
  `WARNING model_catalog: model cache write failed: [Errno 30]
  Read-only file system: '/home/botuser/.cache/chat_bot'`.
- `/home/botuser/.cache/chat_bot` не существовал: `mkdir` отбивался
  `ProtectHome=read-only`, а не правами. Кэш не записывался **никогда**,
  `load_from_cache()` всегда возвращал `False`.

### Почему это важно
- `catalog.source` (`fallback`/`cache`/`api`) нигде не читался — снаружи
  не видно, откуда взят каталог.
- При недоступном API на старте бот поднимался на статическом `MODELS` из
  `models.py` вместо последнего снапшота. `context_window` оттуда попадает в
  `summary_model_problem()` и в карточку модели (`keyboards.py`) — то есть
  устаревшие числа показывались молча.

### Исправлено (правильно, а не «через ReadWritePaths в home»)
- `config.py`: `Settings.models_cache_dir` (`MODELS_CACHE_DIR`), пусто —
  XDG-дефолт; `MODELS_CACHE_TTL` теперь валидируется как положительное число
  (`_parse_positive_int`), раньше падало голым `ValueError` от `int()`.
- `model_catalog.py`: `_resolve_cache_dir(configured)`; `init()` берёт путь из
  настроек. Warning при неудачной записи дополнен каталогом и подсказкой про
  `MODELS_CACHE_DIR`/`CacheDirectory=`.
- `__main__.py`: после стартового `refresh()` в лог пишется
  `model catalog source: api` (INFO) либо `source: fallback — работаем без
  свежего каталога с API` (WARNING).
- `deploy/chat-bot.service`: `CacheDirectory=chat-bot` +
  `CacheDirectoryMode=0700` + `Environment=MODELS_CACHE_DIR=/var/cache/chat-bot`.
  systemd создаёт `/var/cache/chat-bot` и монтирует writable поверх
  `ProtectSystem=strict` — путь не расширяет запись в `$HOME`.
- Тесты: 4 в `test_model_catalog.py` (явный путь, XDG-дефолт, сквозной
  roundtrip, warning при неудаче) + 3 в `test_config.py`
  (`models_cache_dir`, `MODELS_CACHE_TTL`). Тестов: 359 → 366.
- Проверки: ruff, ruff format (55 файлов), mypy (20), pytest — 366 passed.


