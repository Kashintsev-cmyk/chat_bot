# chat_bot

Telegram-бот с моделями Claude 5.5 / GPT-6 / DeepSeek через RouterAI (8 моделей,
capability-реестр — `chat_bot/models.py`).
Архитектура (aiogram 3 + OpenAI-совместимый клиент RouterAI, настройки из окружения)
взята из agent-coder.

## Возможности

- `/start` — приветствие с текущей моделью и размером истории + стартовое меню
  (`Выбрать модель`, `Настройки`, `Что умею`, `Команды`, `Закрыть`)
- `/help` — все команды одной справкой (текст общий с `/start`-меню)
- `/settings` — меню настроек (кнопками):
  - модель — из capability-реестра, по tier'ам (fast / balanced / premium);
  - reasoning effort — уровень рассуждений (`low`, `medium`, `high`, `xhigh`, `max`;
    у DeepSeek Flash и GPT-6 Luna ещё `none` — отключить рассуждение). Кнопка
    показывается только там, где уровень реально применяется — это проверено
    пробой RouterAI 2026-12-18 (`scripts/probe_reasoning.py`), а не метаданными
    провайдера: применяется у DeepSeek, GPT-6*, Claude 5.5 и Fable; у Gemini 4
    рассуждение включено всегда, и уровни ничего не меняют;
  - verbosity — длина ответа (`low`, `medium`, `high`, `xhigh`, `max`;
    доступные уровни зависят от модели);
  - `max_tokens` — лимит токенов ответа, зажимается под лимит модели;
  - web search — вкл/выкл встроенного поиска RouterAI (только для моделей с 🌐;
    у DeepSeek поиска нет вовсе, там кнопка не показывается);
  - показ рассуждений — выводить ли chain-of-thought модели свёрнутым блоком;
  - сжатие истории — вкл/выкл и сколько последних сообщений оставлять без сжатия;
  - system prompt — ввод текстом;
  - сброс настроек к значениям по умолчанию
- `/reset` — сброс настроек **и** очистка истории диалога
- `/new [название]` — создать отдельную сессию, не смешивая историю и сохраняя предыдущую
- `/sessions` — показать список сессий и вернуться к любой из них
- `/model`, `/reasoning`, `/verbosity`, `/web`, `/help` — быстрый доступ без меню
- Любой текст — запрос к выбранной модели с учётом истории
- Фото и картинки-документы — модель с `vision` их смотрит (`chat_bot/images.py`);
  на модели без `vision` — понятный отказ.
- Альбом (несколько фото одним сообщением): Telegram присылает его как отдельные
  сообщения с общим `media_group_id`, поэтому бот копит элементы и отправляет
  **один** запрос со всеми изображениями (`_ALBUM_DEBOUNCE_SEC=1.2`, лимит 10
  вложений). Без склейки 5 скриншотов = 5 отдельных вопросов и 5 оплаченных
  запросов, а модель не видела их вместе.
- Документы: PDF, DOCX, XLSX, PPTX и UTF-8 текстовые файлы (Markdown, TXT,
  JSON/NDJSON/JSONL, CSV/TSV, XML, HTML/HTM, SVG, YAML/YML, PY, SQL, SH).
  Текстовые вложения передаются в запросе как текст, PDF — inline-файлом, а Office
  документы — через временную загрузку в RouterAI Files API. Лимиты (SSOT:
  `chat_bot/attachment_policy.py`): изображение до ~14.9 МБ (в запросе base64 — до 20 МБ), документ до 25 МБ,
  все вложения сообщения вместе до 32 МБ. Стикеры, голос, видео, аудио и геолокация пока не обрабатываются
  (см. §Известные ограничения)
- Сжатие истории: когда диалог становится длинным, старая часть суммаризуется
  той же моделью, которая выбрана для диалога; порог рассчитывается для неё
  с учётом экономических ограничений. При повторных неудачах сжатие временно
  отключается (cooldown), чтобы не ломать диалог. Выброшенные сообщения дописываются в
  JSONL-архив `archive/<chat_id>-<session_id>.jsonl` рядом с `SESSION_DB`
  (`chat_bot/history_archive.py`) — сводка теряет детали, архив их сохраняет
- `MAX_HISTORY` — необязательный жёсткий потолок сообщений (`0` отключает); по умолчанию историю ограничивает компрессия по токеновому бюджету модели
- Длинные ответы делятся на части по лимиту Telegram (4096 символов)
- Ограничение доступа по `ALLOWED_USER_IDS`

## Описание бота и стартовое меню

Тексты, которые пользователь видит до первого запроса, лежат в одном месте —
`chat_bot/texts.py`. Там же — лимиты Bot API (`SHORT_DESCRIPTION_LIMIT=120`,
`DESCRIPTION_LIMIT=512`), которые проверяются тестами: при превышении Telegram
отвечает 400 и описание молча не обновляется.

`SHORT_DESCRIPTION` и `DESCRIPTION` бот выставляет сам при старте
(`set_my_short_description` / `set_my_description` в `_sync_bot_description`),
поэтому карточка бота не расходится с кодом и не правится руками в @BotFather.
Ошибка Telegram на этом шаге только логируется — polling из-за косметики
не падает.

Стартовое меню (`start_menu_keyboard()`) — 5 кнопок:

| Кнопка | Что делает |
|---|---|
| 🤖 Выбрать модель | `CB_MODELS` — существующее tier-подменю моделей |
| ⚙️ Настройки | `CB_MENU` — экран `/settings` |
| ✨ Что умею | `CB_ABOUT` — возможности и список моделей из реестра |
| ❓ Команды | `CB_HELP` — тот же текст, что `/help` |
| ✖️ Закрыть | удаляет меню, чтобы не мешать диалогу |

Список моделей в «Что умею» собирается из `chat_bot/models.py`, а не
хардкодится — после обновления каталога RouterAI описание обновится само.

## Футер ответа

Под каждым ответом модели — строка в `<blockquote>` (серый блок в Telegram):

```
💰 in 1240 / out 380 [· 🧠 205] [· cache 900] [· write 1200] · 0.42₽
```

- `in` / `out` — токены промпта и ответа (из `usage` RouterAI).
- `🧠` — reasoning_tokens, только если > 0 (Claude через RouterAI отдаёт 0 —
  тогда блок не показывается; см. §Известные ограничения).
- `cache` — cached_tokens (чтение из префиксного кэша), если провайдер вернул
  (prompt caching).
- `write` — cache_write_tokens (запись в префиксный кэш, прогрев префикса).
  Первый запрос диалога даёт `write > 0` и `cache = 0`, второй — наоборот.
  RouterAI кладёт оба поля в `prompt_tokens_details`.
- `₽` — стоимость: `usage.cost` от RouterAI, fallback — `pricing.estimate_cost`.

Стиль — как `render_usage` в agent-coder (blockquote + компактные `in / out`).
Реализация: `_cost_footer` в `chat_bot/bot.py`. Мелкие суммы не схлопываются в
«0.00₽»: ниже копейки показываются значащие цифры (`_format_cost`).

Под футером могут идти ещё два блока:

- 🌐 **Источники** — список ссылок, если включён web search и провайдер вернул
  `message.annotations` с `type=url_citation` (`_sources_footer`);
- 💭 **Рассуждения** — `chain-of-thought` модели в свёрнутом
  `<blockquote expandable>`, если пользователь включил их показ
  (`_reasoning_block`). RouterAI отдаёт текст в `message.model_extra["reasoning"]`
  — поля `reasoning_content` в SDK нет (probe 2026-11-22: deepseek-v4.1-flash
  с `reasoning_effort=high` вернул «We need answer one number. 17*23=391…»).
  Текст экранируется и не прогоняется через markdown: рассуждения — черновик.

### Рендеринг ответа (`chat_bot/formatting.py`)

Модели отвечают markdown-ом, Telegram понимает HTML. Конвертер делает:
`**жирный**` → `<b>`, `*курсив*` → `<i>`, `` `код` `` → `<code>`,
```` ```язык ```` → `<pre><code class="language-язык">` (подсветка),
`# Заголовок` → `<b>`, `- пункт` → `• пункт` (с сохранением отступа),
`> цитата` → `<blockquote>`, `[текст](url)` → `<a href>`.

Курсив подчёркиваниями (`_текст_`) **не** поддерживается сознательно: в ответах
про код `read_file`, `snake_case`, `__init__.py` встречаются чаще настоящего
курсива, и любой такой текст ломался бы.

`bot.split_text` режет длинный ответ под лимит Telegram **с учётом HTML**:
чанк закрывается всеми открытыми в нём тегами, следующий — переоткрывает их.
Без этого один разорванный `<b>` на границе давал «can't parse entities», и
Telegram отклонял кусок целиком — разметка всего ответа терялась.

### Как считается стоимость (`chat_bot/pricing.py`)

Основной источник — `usage.cost` из ответа RouterAI. `estimate_cost` работает
как fallback (провайдер не прислал `cost`) и считает так:

```
cost = (uncached_in * input_price
        + cached_in * cache_read_price) * tier_in_factor
       + out * output_price * tier_out_factor
```

- `input_price` / `output_price` / `cache_read_price` — ₽ за 1M токенов из
  каталога RouterAI (`/models`, поле `pricing`). Токен, прочитанный из
  префиксного кэша, дешевле обычного примерно в 10 раз (Haiku: 1.07 ₽ против
  10.68 ₽), поэтому `cached_in` тарифицируется отдельно. `cached_in`
  зажимается к `in` — больше, чем во входе, прочитать нельзя.
- `tier_in_factor` / `tier_out_factor` — long-context тир (`variable_pricings`,
  тип `prompt-threshold`): выше порога провайдер пересчитывает **всю** ставку,
  а не только превышение. Порог и множители у моделей РАЗНЫЕ, причём у OpenAI
  вход и выход дорожают по-разному — пока применялся один множитель на всё,
  оценка стоимости завышалась на четверть:

  | Модели | Порог | Вход | Выход |
  |---|---|---|---|
  | Claude Haiku 5.5 | 100K | ×5 | ×5 |
  | GPT-6 Luna / GPT-6.1 Terra / Sol | 272K | ×2 | ×1.5 |
  | Claude Sonnet 5.5, Opus 5.5 | — | нет тира, цена плоская | — |
  | DeepSeek V4.1 Flash / V4 Pro | — | тир `time-of-day` (по времени суток), не по длине | — |

  Модель без тарифа в `TARIFFS` даёт `cost=None` — цена неизвестна, футер
  не показывает `₽` (это честнее, чем выдуманный ноль).

### Порог сжатия

Триггер сжатия — абсолютный бюджет токенов на историю, а не доля от
`long_context_threshold`. Бюджет задан per-model в
`models.ModelCapabilities.context_budget` (80K–400K: у моделей с дорогим
long-context тиром он зажат ниже порога, у остальных равен оптимуму по
стоимости хода), а `pricing.compression_budget(model)` дополнительно зажимает
его зазором `TIER_SAFETY_GAP = 20_000` до порога подорожания и лимитом входа
провайдера (`endpoints.max_prompt_tokens`, если он меньше окна модели):

```python
compression_budget(model) = min(caps.context_budget, tier.threshold - TIER_SAFETY_GAP)
```

Зазор нужен, чтобы оценка токенов (она приблизительная — по символам, без
токенизатора) не успела перепрыгнуть тир между проверкой и реальным запросом.
У моделей без ценового тира (Sonnet, Opus, DeepSeek, Flash) зазор не играет
роли — остаётся только `context_budget`. Почему бюджеты именно такие —
`docs/COMPRESSION_COST.md`.

## Архив сжатой истории

`compression.compress()` заменяет старую часть диалога сводкой — детали
(номера, пути, имена) теряются безвозвратно. Поэтому перед заменой выброшенные
сообщения дописываются в
`<каталог SESSION_DB>/archive/<chat_id>-<session_id>.jsonl` — одна JSON-строка
на сообщение, файл только дописывается (`chat_bot/history_archive.py`).

- Архив включается вместе с персистом: каталог выводится из `SESSION_DB`.
  Пустой `SESSION_DB` — архив выключен, сжатие работает как раньше.
- В архив попадает полный текст до PTL-урезаний: `compress()` запоминает
  исходный `old` и архивирует его, а не усечённый ретраями вариант.
- Ошибка записи не отменяет сжатие: сбой архива логируется как warning,
  рабочий ход пользователя не теряется.
- `/reset`, `/new` и удаление сессии чистят архив этой сессии
  (`BotApp._forget_archive`).
- Инструментов поиска по архиву в боте нет (в отличие от `search_history`
  в agent-coder) — это страховка и материал для разбора инцидентов.

## Установка

    python3.12 -m venv .venv
    source .venv/bin/activate
    uv pip install -r requirements-dev.txt

## Установка веб-чата на iPhone

Откройте `https://chat.free-example.online` в Safari, нажмите «Поделиться» →
«На экран “Домой”» и подтвердите добавление. Затем запускайте чат с появившейся
иконки — он откроется без адресной строки и панели Safari. Если iOS предлагает
опцию «Открывать как веб-приложение», оставьте её включённой.

Войдите через Telegram уже из установленного приложения: iOS хранит его сессию
отдельно от Safari. В приложении используется фирменный знак — градиентная
лавандовая искра на графитовом фоне, в тон интерфейсу.

## Веб-чат

Веб-интерфейс поддерживает выбор модели в боковом меню и выбор уровня
рассуждений для отдельного запроса. Боковое меню открывается кнопкой меню и
показывается поверх переписки с затемнённым фоном; закрывается повторным
нажатием на кнопку, кликом по фону, клавишей Escape или выбором сессии.
Одинаковое поведение используется в браузерной и установленной PWA-версиях.
В блоках с кодом панель инструментов остаётся видимой при прокрутке переписки.
Изменения веб-файлов применяются после обновления страницы или перезагрузки
установленного PWA; перезапуск Python-сервиса для них не требуется. Общие
архитектурные принципы для desktop, mobile и PWA описаны в
[`docs/FRONTEND.md`](docs/FRONTEND.md).

## Настройка

    cp .env.example .env
    # заполнить BOT_TOKEN и ROUTERAI_API_KEY

Переменные — см. `.env.example`. Основные:

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `BOT_TOKEN` | токен бота от @BotFather | — (обязательно) |
| `ROUTERAI_API_KEY` | ключ RouterAI | — (обязательно) |
| `DEFAULT_MODEL` | модель для новых пользователей | `anthropic/claude-sonnet-5.5` |
| `MAX_TOKENS` | общий лимит ответа; `0` — максимум выбранной модели | `0` |
| `COMPRESSION_ON` | сжатие истории по умолчанию (`1`/`0`) | `1` |
| `MAX_HISTORY` | жёсткий потолок сообщений; `0` отключает лимит | `0` |
| `SESSION_DB` | путь к SQLite-файлу сессий; пусто = только память (и без архива) | пусто |
| `ALLOWED_USER_IDS` | id через запятую; пусто = доступ всем | пусто |

## Запуск

    python -m chat_bot

## systemd

Шаблон: `deploy/chat-bot.service` (работает от `botuser`, читает `.env`,
логи в journal). Установка в систему требует root:

    sudo cp deploy/chat-bot.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now chat-bot

Логи: `journalctl -u chat-bot -f`.

## Перезапуск (systemd-бот)

    sudo systemctl restart chat-bot.service

Короткий вариант через botctl (после добавления сервиса в `SERVICES`):

    sudo botctl restart chat-bot
    sudo botctl status chat-bot
    sudo botctl logs-follow chat-bot

Если systemctl отвечает Unit … could not be found — имя юнита
расходится с ожидаемым, проверьте systemctl list-units | grep chat.

## Проверки

Локально — основной профиль стандарта:

    ruff check .
    ruff format --check .
    mypy
    pytest -q

`mypy` вызывается без аргументов: список файлов берётся из `[tool.mypy].files`
(`pyproject.toml`), сейчас это пакет `chat_bot`. Каталог `tests/` в проверку
типов не входит — `mypy .` показывает там ~52 ошибки `arg-type`
(`SimpleNamespace` вместо `Session`). Это известное ограничение, а не сбой CI.

В CI (`.github/workflows/ci.yml`) к этому добавляется расширенный профиль:

    pytest -q --cov --cov-report=term-missing   # покрытие, сейчас ~74%
    bandit -q -r . -x .venv,venv,.git,__pycache__,.backups -ll
    pip-audit -r requirements-dev.txt
    python -m build

`bandit` идёт с `-ll` (только Medium/High). Без фильтра он даёт ~848 находок,
и все они Low: `B101` — `assert` (идиома pytest), `B105`/`B106` — фиктивные
токены вида `'1:x'` в фикстурах. True positive ноль, поэтому фильтр убирает
шум, а не скрывает проблему.

Полный прогон одной командой — `run_checks` в agent-coder (ruff + pytest);
bandit там пропускается, пока в проекте нет `[tool.bandit]` или `bandit.yaml`.

## Структура

    chat_bot/
      __main__.py     # точка входа: загрузка .env, логирование, запуск
      bot.py          # BotApp: команды, callbacks меню, диалог с компрессией
      compression.py  # split_point, should_compress, compress (retry + cooldown), build_context
      config.py       # Settings.from_env с валидацией
      formatting.py   # markdown модели → Telegram HTML (код, списки, ссылки, курсив)
      history_archive.py # JSONL-архив выброшенных сжатием сообщений (рядом с SESSION_DB)
      images.py       # загрузка и подготовка картинок под vision-модели
      documents.py    # проверка документных вложений и RouterAI file parts
      keyboards.py    # меню /settings, tier-подменю моделей, стартовое меню
      llm.py          # build_request_kwargs, клиент поверх AsyncOpenAI (RouterAI)
      llm_retry.py    # complete_with_ptl_retry: drop 20% истории при PTL
      messages.py     # Message (вынесен для разрыва циклического импорта)
      models.py       # capability-реестр: 8 моделей, tier, vision/reasoning/verbosity
      pricing.py      # стоимость ответа из usage.cost + fallback TARIFFS
      settings.py     # UserSettings: модель, system, reasoning, verbosity, max_tokens, сжатие
      state.py        # Session и SessionStore: история, lock на пользователя
      storage.py      # SQLite-персист сессий + graceful-деградация до памяти
      texts.py        # описание бота, /start, /help, «Что умею» + лимиты Bot API
    tests/            # pytest (asyncio_mode=auto)
    deploy/           # systemd-юнит (chat-bot.service)
    main.py           # альтернативный entry point

## Известные ограничения

- Сессии и история персистентны только при заданном `SESSION_DB` и при юните
  с `StateDirectory`/`ReadWritePaths`; иначе хранятся в памяти и теряются после
  перезапуска (в журнале — `persist отключён: …`).
- Архив сжатой истории пишется в `<каталог SESSION_DB>/archive/`, поэтому
  требует того же `ReadWritePaths`, что и сама база. Неписабельный каталог —
  не ошибка: `history_archive.append_messages` вернёт 0 и залогирует warning,
  сжатие пройдёт без архива.
- Документы принимаются только из whitelist в `chat_bot/documents.py`, максимум 25 МБ
  на документ (типы и лимиты — из `chat_bot/attachment_policy.py`):
  PDF, DOCX/XLSX/PPTX и UTF-8 текстовые форматы (MD/Markdown, TXT, JSON/NDJSON/JSONL,
  CSV/TSV, XML, HTML/HTM, SVG, YAML/YML, PY, SQL, SH). Архивы ZIP, бинарные форматы
  вне whitelist и документы с некорректной сигнатурой/кодировкой отклоняются.
  Текстовые файлы обрабатываются локально как текст; PDF отправляется inline в
  Chat Completions; Office-файлы загружаются во временное хранилище RouterAI и
  удаляются после запроса. Office требует модель с `file_input`; PDF может быть
  маршрутизирован RouterAI и для модели без этой capability. Форматы не означают
  поддержку аудио: ни одна из используемых моделей не заявляет входную audio-modality.
- Каталог моделей: путь к дисковому кэшу задаётся `MODELS_CACHE_DIR`; в юните —
  `CacheDirectory=chat-bot` + `Environment=MODELS_CACHE_DIR=/var/cache/chat-bot`.
  Без этого XDG-дефолт `~/.cache/chat_bot` отбивается `ProtectHome=read-only`
  (`EROFS`), и при недоступном API на старте бот поднимается на статическом
  `models.MODELS` вместо последнего снапшота.
- Нет fallback между моделями при ошибках RouterAI (есть только сообщение об ошибке).
- Стикеры, голос, видео, аудио и геолокация не обрабатываются: catch-all
  хендлера нет, бот на них молчит.
- Нет стриминга ответа: пользователь ждёт полный ответ модели.
- Работа с реальным Telegram и RouterAI проверена только тестами, без живого прогона.
