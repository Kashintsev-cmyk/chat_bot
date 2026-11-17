# PLAN — chat_bot (capability-реестр + LLM-надёжность)

Источник правды по статусу. Обновлять при закрытии/открытии шага.
Стиль: docs/STYLE.md (v1) + docs/STYLE_EXAMPLES.md.
Последнее обновление: 2026-11-17 (ревизия кода, находки N1–N9).

## Найдено при ревизии 2026-11-17

Проверено чтением кода + прогоном на живом RouterAI. Порядок = приоритет.

- **N1 (P0, блокер UX)** — `bot.py:205`: единственный хендлер `@router.message(F.text)`.
  Фото, документы, стикеры, голос не отдаются ни одному хендлеру → бот **молчит**,
  без отказа и без подсказки. При этом 6 из 8 моделей в `models.py` имеют
  `vision=True`. Стоимость: полдня. Боль/час — максимальная.
- **N2 (P0, мёртвая функция)** — `bot.py:224-239`: `_chat()` вызывает
  `complete_with_ptl_retry()` без `verbosity=s.verbosity`. Параметр в
  `complete_with_ptl_retry` есть (default `""`), в `build_request_kwargs`
  обрабатывается (`llm.py:96`), UI и per-user настройка работают (M2a/M2b
  закрыты) — но до запроса значение не доходит **никогда**. Настройка
  «📏 Длина ответа» не влияет ни на что. Фикс — один аргумент + тест.
- **N3 (P1, маскировка ошибок)** — `llm.py:232`: `response.choices[0].message.content`
  без проверки на `None`. RouterAI умеет вернуть **HTTP 200 с телом `{"error": ...}`**
  (воспроизведено: `Invalid 'max_output_tokens': ... Expected >= 16, but got 8`
  для OpenAI-моделей). Тогда `response.choices is None` → `TypeError`, который
  вылетает **вне** `try` внутри `_call()` (там ловятся только классы openai),
  попадает в широкий `except Exception` (`bot.py:247`) → пользователь видит
  общий `ERROR_TEXT` вместо причины. Фикс: валидировать `choices` и
  поднимать `LLMError` с текстом провайдера.
- **N4 (P1)** — `pricing.py:15`: `LONG_CONTEXT_THRESHOLD = 100_000` захардкожен,
  а в `models.py` у DeepSeek `long_context_threshold=128_000`. При 100–128k
  токенов fallback-оценка применит множитель ×5, которого провайдер не возьмёт.
  **Уточнение ранней гипотезы:** «нет тарифов → нет стоимости» — неверно.
  Проверено живыми запросами: RouterAI отдаёт `usage.cost` напрямую, и
  `_read_usage` (`llm.py:132-140`) его читает. Для DeepSeek и всех трёх GPT
  `completion.cost` приходит, футер стоимости работает. `TARIFFS` — только
  fallback на случай отсутствия `usage.cost`. Severity понижена.
- **N5 (P1)** — `/reset` расходится с собственной справкой. `/help` (bot.py:185)
  обещает «сбросить настройки», а `on_reset` (bot.py:190-199) вызывает только
  `reset_history()`. Сброс настроек есть лишь в меню (`CB_RESET_CONFIRM`,
  bot.py:452-455), где вызываются оба. Фикс: либо `reset_settings()` в
  `on_reset`, либо честный текст в `/help`.
- **N6 (P1, код закрыт, эксплуатация — за root)** — история жила только в памяти:
  `state.py:48` `self._sessions: dict[int, Session]`. Каждый деплой идёт через
  `pkill -9 -f "python -m chat_bot"` → терялись история **и**
  `CompressionState.summary`. Закрыто коммитом `0f20247`:
  `chat_bot/storage.py` (SQLite + graceful-деградация до памяти),
  `SessionStore.ensure_loaded()` (однократная подгрузка с диска), `save`/`forget`
  после каждого изменения, `SESSION_DB` в `config.py`. В unit'ы добавлены
  `StateDirectory=chat-bot` + `ReadWritePaths=/var/lib/chat-bot`.
  Ключ по-прежнему только `user_id`: DM и группа одного юзера делят историю.
  Риск низкий — `ALLOWED_USER_IDS=201821839` (один юзер, групп нет).
- **N7 (P2)** — `bot.py:242-252`: любой `LLMError` → `ERROR_TEXT`, fallback-цепочки
  нет. Retryable-ошибка после `_with_retry` (3 попытки) убивает запрос, хотя
  соседняя модель ответила бы. История при ошибке откатывается корректно (`pop`).
- **N8 (P2, уточнение)** — триггер компрессии **не мёртв**, как казалось по
  `config.py:51` (`max_history=40`). В реальном `.env` стоит `MAX_HISTORY=100`.
  `should_compress` (`compression.py:85`) срабатывает на `0.8 * long_context_threshold`:
  для Claude (100k) это 80k токенов ≈ 240k символов, для DeepSeek (128k) — 102k
  токенов ≈ 307k символов. При 100 сообщениях порог достигается, если среднее
  сообщение длиннее ~2.4–3k символов. Т.е. сжатие включается, но поздно —
  защищает от ×5 наценки, а не от PTL (контекст 1M). Осознанное решение, не баг.
- **N9 (P3, чистка)** — `docs/PLAN.md` сам себе противоречил: P1.1 стоял в
  «В работе» с полностью закрытым чек-листом, P1.1b — в «Открыто» с пометкой
  «(закрыт)». Исправлено этой ревизией.

## Сделано

### P0 — capability-реестр (закрыт)
- [x] P0.0 probe RouterAI (docs/capabilities.json) — 8 моделей, 5 reasoning levels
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
- [x] N1: медиа (фото/документ) — `chat_bot/images.py`, `_on_media`, vision-гейт  (961d781)
- [x] N2: `verbosity` доходит до запроса  (f436ae0)
- [x] N3: валидация ответа провайдера вместо `TypeError`  (f436ae0)
- [x] N4: порог long-context из реестра моделей  (fea147c)
- [x] N5: `/reset` сбрасывает и настройки, и историю  (95aa007)
- [x] N6: SQLite-персист сессий + `StateDirectory`/`ReadWritePaths` в эталоне unit'а  (0f20247)
- ⚠️ N6 требует применения unit'а от root — см. §Инфраструктура

### Меню (M0–M4a, закрыт)
- [x] M0: handler для CB_NOOP (tier-заголовки)  (a8cd6ba)
- [x] M1: tier-подменю моделей  (da03547)
- [x] M2a: verbosity — caps + settings + llm  (aad6b65)  ⚠️ см. N2
- [x] M2b: UI verbosity  (ac67246)
- [x] M4a: /new /model /reasoning /verbosity /help + set_my_commands  (b46aa8f)

## Открыто

### Порядок работ

1. ~~N1~~ — закрыт (961d781)
2. ~~N2~~ — закрыт (f436ae0)
3. ~~N3~~ — закрыт (f436ae0)
4. ~~N4~~ — закрыт (fea147c)
5. ~~N5~~ — закрыт (95aa007)
6. ~~N6~~ — код закрыт (0f20247); осталось применение unit'а от root
7. N7 — fallback-цепочка моделей
8. M3 / M4b / M5 — меню (косметика)
9. P1.2 — refresh_models() с TTL (последнее: реестр меняется раз в полгода)

### P1.3 — session key (chat_id, user_id) + SQLite  ← половина закрыта
SQLite-персист готов (`chat_bot/storage.py`, `0f20247`). Осталось: ключ сейчас
только `user_id`, поэтому DM и группа одного юзера делят историю. Для одного
пользователя без групп это не проявляется; менять ключ — вместе с появлением
групп.

### Закрытые пункты (P0.5/P0.6/P0.7)
Перенесены в §Сделано — см. N1 (961d781), N2 и N3 (f436ae0). Здесь не дублирую,
чтобы план не противоречил сам себе.

### P1.4 — fallback-цепочка Opus→Sonnet→Haiku (= N7)
При LLMError(retryable=True) после _with_retry — следующая модель, футер
«отвечено X».

### P1.2 — refresh_models() с TTL
ALLOWED_MODELS в .env + pull /v1/models TTL 1ч + non-blocking + fallback
на статический models.py (agent_coder/telegram/bot.py:95).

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
      Добавлены `StateDirectory=chat-bot` + `StateDirectoryMode=0700` +
      `ReadWritePaths=/var/lib/chat-bot`. В `.env` нужен
      `SESSION_DB=/var/lib/chat-bot/sessions.db`.
      **Осталось от root** — то же в `/etc/systemd/system/chat-bot.service`:
      `sudo cp deploy/chat-bot.service /etc/systemd/system/chat-bot.service &&
       sudo systemctl daemon-reload && sudo systemctl restart chat-bot`.
      Без этого бот работает как раньше (в памяти) и пишет warning в журнал.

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
