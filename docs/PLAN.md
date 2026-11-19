# PLAN — chat_bot (capability-реестр + LLM-надёжность)

Источник правды по статусу. Обновлять при закрытии/открытии шага.
Стиль: docs/STYLE.md (v1) + docs/STYLE_EXAMPLES.md.
Последнее обновление: 2026-11-19 (N10: архив сжатой истории + надёжность
сжатия, cache_write в футере; сверка плана с кодом после `b1ed39a`).

## Найдено при ревизии 2026-11-17

Проверено чтением кода + прогоном на живом RouterAI. Порядок = приоритет.

- **N1 (P0, блокер UX) — закрыт наполовину** — `bot.py:223` теперь
  `@router.message(F.photo | F.document)`, рядом `bot.py:227` — `F.text`.
  Фото и картинки-документы доходят до модели (`_on_media`, `bot.py:246`,
  vision-гейт в `chat_bot/images.py`). **Остаток:** единого
  `@router.message()` (catch-all) нет, поэтому стикеры, голос, видео, аудио
  и геолокация по-прежнему не отдаются ни одному хендлеру → бот **молчит**,
  без отказа и без подсказки. `vision=True` — у **7 из 8** моделей
  (`vision=False` только у `deepseek/deepseek-v4-pro-0813`, `models.py:155`).
  Остаток: полдня (catch-all + один текст-отказ). Боль/час — максимальная.
- **N2 (P0, мёртвая функция) — закрыт `f436ae0`** — `_chat()` (`bot.py:307`)
  вызывает `complete_with_ptl_retry()` с `verbosity=s.verbosity`
  (`bot.py:330`). Параметр в `complete_with_ptl_retry` есть (`llm.py:206`),
  в `build_request_kwargs` обрабатывается (`llm.py:77`, `llm.py:96-97`), UI и
  per-user настройка работают (M2a/M2b закрыты). Покрыто тестами
  `tests/test_bot_chat.py:80,101`. История находки оставлена для контекста.
- **N3 (P1, маскировка ошибок) — закрыт `f436ae0`** — раньше
  `response.choices[0].message.content` читался без проверки на `None`.
  RouterAI умеет вернуть **HTTP 200 с телом `{"error": ...}`**
  (воспроизведено: `Invalid 'max_output_tokens': ... Expected >= 16, but got 8`
  для OpenAI-моделей). Тогда `response.choices is None` → `TypeError`, который
  вылетал **вне** `try` внутри `_call()` (там ловятся только классы openai),
  попадал в широкий `except Exception` (`bot.py:295`, `bot.py:339`) →
  пользователь видел общий `ERROR_TEXT` вместо причины. Сейчас: `_response_error`
  (`llm.py:123`) вытаскивает текст провайдера → `LLMError` (`llm.py:257`),
  пустые `choices` → отдельный `LLMError` (`llm.py:260`).
- **N4 (P1) — закрыт `fea147c`** — раньше `pricing.py:18`
  `LONG_CONTEXT_THRESHOLD = 100_000` был захардкожен, а в `models.py` у DeepSeek
  `long_context_threshold=128_000`. При 100–128k токенов fallback-оценка
  применяла множитель ×5, которого провайдер не берёт. Сейчас
  `long_context_threshold(model)` (`pricing.py:37-42`) берёт порог из реестра;
  константа `pricing.py:18` осталась только fallback для неизвестной модели.
  **Уточнение ранней гипотезы:** «нет тарифов → нет стоимости» — неверно.
  Проверено живыми запросами: RouterAI отдаёт `usage.cost` напрямую, и
  `_read_usage` (`llm.py:144`) его читает. Для DeepSeek и всех трёх GPT
  `completion.cost` приходит, футер стоимости работает. `TARIFFS` — только
  fallback на случай отсутствия `usage.cost`. Severity понижена.
- **N5 (P1) — закрыт `95aa007`** — `/reset` снова сходится со справкой.
  `/help` (`bot.py:183`, текст на `bot.py:197`) обещает «сбросить настройки и
  историю», и `on_reset` (`bot.py:202-217`) вызывает и `reset_settings()`
  (`bot.py:210`), и `reset_history()` (`bot.py:211`). Меню
  (`CB_RESET_CONFIRM`, `bot.py:552-555`) делает то же самое.
- **N6 (P1, код закрыт, эксплуатация — за root)** — история жила только в памяти:
  `state.py:76` `self._sessions: dict[int, Session]`. Каждый деплой идёт через
  `pkill -9 -f "python -m chat_bot"` → терялись история **и**
  `CompressionState.summary`. Закрыто коммитом `0f20247`:
  `chat_bot/storage.py` (SQLite + graceful-деградация до памяти),
  `SessionStore.ensure_loaded()` (однократная подгрузка с диска), `save`/`forget`
  после каждого изменения, `SESSION_DB` в `config.py`. В эталонный unit
  добавлены `StateDirectory=chat-bot` + `ReadWritePaths=/var/lib/chat-bot`.
  **Живой unit не обновлён** — см. §Инфраструктура; в журнале на каждой
  итерации `persist отключён: Read-only file system`.
  Ключ — `chat_id` (`SessionStore` в `state.py`, `storage.py`): DM и группа
  больше не делят историю, а участники одной группы делят её между собой.
  Доступ при этом проверяется по `user_id` (`ALLOWED_USER_IDS`), см. P1.3.
- **N7 (P2, открыт)** — `bot.py:334-343`: любой `LLMError` → `ERROR_TEXT`,
  fallback-цепочки нет. Retryable-ошибка после `_with_retry` (3 попытки) убивает
  запрос, хотя соседняя модель ответила бы. Футера «отвечено X» в коде **нет** —
  это замысел из P1.4. История при ошибке откатывается корректно (`_rollback`).
- **N8 (P2, уточнение)** — триггер компрессии **не мёртв**, как казалось по
  `config.py:51` (`max_history=40`). В реальном `.env:16` стоит `MAX_HISTORY=100`.
  `should_compress` (`compression.py:79`) срабатывает на
  `long_context_threshold * _COMPRESS_TRIGGER_RATIO` (`compression.py:30`, `:92`):
  для Claude (100k) это 80k токенов ≈ 240k символов, для DeepSeek (128k) — 102k
  токенов ≈ 307k символов. При 100 сообщениях порог достигается, если среднее
  сообщение длиннее ~2.4–3k символов. Т.е. сжатие включается, но поздно —
  защищает от ×5 наценки, а не от PTL (контекст 1M). Осознанное решение, не баг.
- **N9 (P3, чистка)** — `docs/PLAN.md` сам себе противоречил: P1.1 стоял в
  «В работе» с полностью закрытым чек-листом, P1.1b — в «Открыто» с пометкой
  «(закрыт)». Исправлено этой ревизией.

## Сделано

### P0 — capability-реестр (закрыт)
- [x] P0.0 probe RouterAI — 8 моделей, 5 reasoning levels, снято 2026-11-16
      ⚠️ артефакт `docs/capabilities.json` **не сохранён в репозиторий**
      (`git log --all -- docs/capabilities.json` пуст), хотя этот пункт и
      `models.py:3-5` ссылаются на него как на источник правды. Данные probe'а
      живут только в таблице `models.py` и в §Известные ограничения ниже.
- [x] P0.1 models.py: ModelCapabilities + tier + long_context_threshold  (f6b7357)
- [x] P0.2 llm.py: build_request_kwargs(ModelInfo) + LLMError.retryable  (a0c1536)
- [x] P0.3 settings.py: clamp_to_model  (10df9ff)
- [x] P0.4 keyboards.py + bot.py: меню из caps + tier-секции  (2681b17)

### P1.1 — триггер компрессии по токенам (закрыт)
- [x] should_compress() по long_context_threshold * 0.8
- [x] compress(long_context_threshold=...) kwarg
- [x] bot.py: _long_context_threshold(session)
- [x] старые тесты compress() → long_context_threshold=0 (bypass триггера)
- [x] коммит feat(compression)  (369fcd5)
- ⚠️ поведение при дефолтах — см. N8

### P1.1b — PTL-retry на main LLM call (закрыт)
- [x] llm_retry.complete_with_ptl_retry: drop 20% + повтор до PTL_MAX_RETRIES
- [x] bot.py: _chat() через хелпер; отдельная ветка except ContextLengthError
- [x] compression.py: PTL_MAX_RETRIES / drop_oldest_rounds публичные
- [x] tests/test_llm_retry.py: 5 кейсов

### Находки N1–N6 (закрыты)
- [x] N1: медиа (фото/документ) — `chat_bot/images.py`, `_on_media` (`bot.py:246`), vision-гейт  (961d781)
      ⚠️ **остаток (открыт):** catch-all `@router.message()` нет — стикеры/голос/видео/аудио/location молчат, см. N1
- [x] N2: `verbosity` доходит до запроса — `bot.py:330`  (f436ae0)
- [x] N3: валидация ответа провайдера вместо `TypeError` — `llm.py:123,257,260`  (f436ae0)
- [x] N4: порог long-context из реестра моделей — `pricing.py:37-42`  (fea147c)
- [x] N5: `/reset` сбрасывает и настройки, и историю — `bot.py:210-211`  (95aa007)
- [x] N6: SQLite-персист сессий + `StateDirectory`/`ReadWritePaths` в эталоне unit'а  (0f20247)
- [x] N6b: probe writability at startup вместо первой записи — `storage.py`, warning в журнал  (1b653ad)
- ⚠️ N6 требует применения unit'а от root — см. §Инфраструктура

### Меню (M0–M4a, закрыт)
- [x] M0: handler для CB_NOOP (tier-заголовки)  (a8cd6ba)
- [x] M1: tier-подменю моделей  (da03547)
- [x] M2a: verbosity — caps + settings + llm  (aad6b65)
- [x] M2b: UI verbosity  (ac67246)
- [x] M4a: /new /model /reasoning /verbosity /help + set_my_commands  (b46aa8f)

### Футер ответа (958a446)
- [x] blockquote-стиль как render_usage в agent-coder:
      `<blockquote>💰 in X / out Y [· 🧠 Z] [· cache C] [· write W] · N.NN₽</blockquote>`
- [x] Completion + cache_read_tokens (prompt_tokens_details.cached_tokens)
- [x] Completion + cache_write_tokens (prompt_tokens_details.cache_write_tokens)
      — видно, прогрет ли префикс (2026-11-19)
- [x] _send_answer больше не эскейпит footer через html.escape
- [ ] N7 «футер отвечено X» (model name) — не входит; P1.4 (fallback)
      реально нужна для отличия fallback-ответа

### N10 — сжатие теряло детали безвозвратно (закрыт 2026-11-19)
- [x] M10.1 `chat_bot/history_archive.py`: JSONL-архив выброшенных сообщений
      в `<каталог SESSION_DB>/archive/<chat_id>-<session_id>.jsonl`
- [x] M10.2 `compression.py`: `Archiver`, `archive=` kwarg, `_archive_old()`;
      архивируется исходный `old` (до PTL-урезаний)
- [x] M10.3 `bot.py`: `_archive_dir`, archive-колбэк в `_maybe_compress`,
      `_forget_archive` при `/reset`/`/new`/удалении сессии
- [x] M10.4 `summary_model_problem()` + `SUMMARY_MIN_CONTEXT_RATIO=1.25`,
      warning на старте: суммаризатор с малым окном ломает сжатие в рантайме
- [x] M10.5 тесты: `tests/test_history_archive.py`, дополнения в
      `test_compression.py`
- [x] M10.6 `storage.py`: `_non_negative_int()` для `last_*_tokens` при restore
- [x] M10.7 `model_catalog.py`: валидация кэша (`_version`, `_loaded_at`, `models`)
- ⚠️ остаток: инструмента поиска по архиву (`search_history`) в боте нет —
      архив читается только руками. Если понадобится, это отдельная фича.

## Открыто

### Порядок работ

1. **N1 (остаток)** — catch-all `@router.message()`: стикеры/голос/видео/аудио/location
   получают вежливый отказ вместо молчания (P0, полдня)
2. ~~N2~~ — закрыт (f436ae0)
3. ~~N3~~ — закрыт (f436ae0)
4. ~~N4~~ — закрыт (fea147c)
5. ~~N5~~ — закрыт (95aa007)
6. ~~N6~~ — код закрыт (0f20247, 1b653ad); осталось применение unit'а от root
7. N7 = P1.4 — fallback-цепочка моделей
8. P1.2 — refresh_models() с TTL (последнее: реестр меняется раз в полгода)
9. ~~P1.3~~ — закрыт: ключ сессии = `chat_id`, доступ по `user_id`
10. M3 / M4b / M5 — меню (косметика)

### P1.2 — refresh_models() с TTL
ALLOWED_MODELS в .env + pull /v1/models TTL 1ч + non-blocking + fallback
на статический models.py (agent_coder/telegram/bot.py:95).
Причина отложенности: реестр RouterAI меняется раз в полгода, ручного
обновления `models.py` достаточно.

### P1.3 — session key (chat_id, user_id)  ← закрыто
Было: ключ сессии — `user_id` (`state.py:76`), поэтому DM и группа одного юзера
делили историю. Теперь ключ — `chat_id`: `SessionStore.get/ensure_loaded/save/
forget` и `SessionStorage` работают с `chat_id`, миграция v1→v2
переименовывает колонку. Разделены две вещи:

- **доступ** — по `user_id` (`ALLOWED_USER_IDS`, `_uid()`), т.е. кто может писать;
- **ключ сессии** — по `chat_id` (`_chat_id()` / `BotApp._session_key()`), т.е.
  чья это история.

Следствия: участники одной группы делят историю группы; один и тот же юзер в
личке и в группе имеет две независимые истории. Покрыто
`tests/test_session_key.py` (6 тестов).

### P1.4 — fallback-цепочка Opus→Sonnet→Haiku (= N7)
При LLMError(retryable=True) после `_with_retry` — следующая модель, футер
«отвечено X». В коде фичи нет (см. N7); ставить в `_chat()` (`bot.py:307`).

### Меню (открыто)
- [ ] M3: web_toggle заглушка + бейджи в settings_text
- [ ] M4b: inline «💰 Стоимость» + «🗜 Сжать сейчас» + Session.last_completion
- [ ] M5: cost в settings_text (зависит от M4b)

## Инфраструктура — todo для root

- [ ] Добавить `chat-bot` в `SERVICES` в `/usr/local/bin/botctl`:
      `sudo sed -i 's|^SERVICES="\(.*\)"$|SERVICES="\1 chat-bot"|' /usr/local/bin/botctl`
      Причина: `botuser` имеет `NOPASSWD: botctl *` и docker read-only, но не
      `sudo cp/sed/systemctl`. `chat-bot.service` живёт в systemd, но не в
      `botctl`. До этого — только `pkill -9 -f "python -m chat_bot"` (Restart=on-failure).
- [x] Для N6/P1.3: `ReadWritePaths` в эталонном unit'е (`deploy/chat-bot.service`).
- [x] Применено root'ом 2026-11-17: journal 10:07 `persist сессий включён:
      /var/lib/chat-bot/sessions.db`, каталог `0700 botuser:botuser`,
      `sessions.db` пишется. N6 закрыт по факту, не только в коде.
      Добавлены `StateDirectory=chat-bot` + `StateDirectoryMode=0700` +
      `ReadWritePaths=/var/lib/chat-bot`. В `.env` нужен
      `SESSION_DB=/var/lib/chat-bot/sessions.db`.
      **Осталось от root** — то же в `/etc/systemd/system/chat-bot.service`:
      `sudo cp deploy/chat-bot.service /etc/systemd/system/chat-bot.service &&
       sudo systemctl daemon-reload && sudo systemctl restart chat-bot`.
      Без этого бот работает как раньше (в памяти) и пишет warning в журнал.
      **Фактическое состояние на 2026-11-17:** в живом
      `/etc/systemd/system/chat-bot.service` нет `StateDirectory`/`ReadWritePaths`
      и нет `/var/lib/chat-bot`, поэтому journal на каждой итерации пишет
      `persist отключён: Read-only file system`. Т.е. пункт **не выполнен**,
      код готов — ждёт `sudo` от root.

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
- Минимум `max_tokens` у моделей различается: OpenAI-модели требуют >= 16
  (проверено 2026-11-17). `MAX_TOKENS_CHOICES` начинается с 1024, поэтому
  через UI недостижимо, но значение приходит в теле ошибки с HTTP 200 — см. N3.
