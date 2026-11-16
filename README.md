# chat_bot

Telegram-бот с моделями Claude 5.5 через RouterAI: Haiku 5.5, Sonnet 5.5 и Opus 5.5.
Архитектура (aiogram 3 + OpenAI-совместимый клиент RouterAI, настройки из окружения)
взята из agent-coder.

## Возможности

- `/start` — приветствие и подсказка
- `/settings` — меню настроек (кнопками):
  - модель: Haiku 5.5 / Sonnet 5.5 / Opus 5.5 (у каждого пользователя своя);
  - reasoning effort — уровень рассуждений (`none`, `low`, `medium`, `high`, `max`;
    доступные уровни зависят от модели);
  - `max_tokens` — лимит токенов ответа;
  - сжатие истории — вкл/выкл и сколько последних сообщений оставлять без сжатия;
  - system prompt — ввод текстом;
  - сброс настроек к значениям по умолчанию
- `/reset` — очистка истории диалога (настройки остаются)
- Любой текст — запрос к выбранной модели с учётом истории
- Сжатие истории: когда диалог становится длинным, старая часть суммаризуется
  моделью `SUMMARY_MODEL`; при повторных неудачах сжатие временно отключается
  (cooldown), чтобы не ломать диалог
- Жёсткий потолок истории `MAX_HISTORY` сообщений: сверх него старое отбрасывается
- Длинные ответы делятся на части по лимиту Telegram (4096 символов)
- Ограничение доступа по `ALLOWED_USER_IDS`

## Установка

    python3.12 -m venv .venv
    source .venv/bin/activate
    uv pip install -r requirements-dev.txt

## Настройка

    cp .env.example .env
    # заполнить BOT_TOKEN и ROUTERAI_API_KEY

Переменные — см. `.env.example`. Основные:

| Переменная | Назначение | По умолчанию |
|---|---|---|
| `BOT_TOKEN` | токен бота от @BotFather | — (обязательно) |
| `ROUTERAI_API_KEY` | ключ RouterAI | — (обязательно) |
| `DEFAULT_MODEL` | модель для новых пользователей | `anthropic/claude-sonnet-5.5` |
| `SUMMARY_MODEL` | модель для сжатия истории | `anthropic/claude-haiku-5.5` |
| `MAX_TOKENS` | лимит токенов ответа | `4096` |
| `COMPRESSION_ON` | сжатие истории по умолчанию (`1`/`0`) | `1` |
| `KEEP_RECENT` | сообщений без сжатия по умолчанию | `6` |
| `MAX_HISTORY` | жёсткий потолок истории, сообщений | `40` |
| `ALLOWED_USER_IDS` | id через запятую; пусто = доступ всем | пусто |

## Запуск

    python -m chat_bot

## systemd

Шаблон: `deploy/chat_bot-bot.service` (работает от `botuser`, читает `.env`,
логи в journal). Установка в систему требует root:

    sudo cp deploy/chat_bot-bot.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now chat_bot-bot

Логи: `journalctl -u chat_bot-bot -f`.

## Перезапуск (systemd-бот)

    sudo systemctl restart chat_bot-bot.service

Короткий вариант через botctl:

    sudo botctl restart chat_bot-bot
    sudo botctl status chat_bot-bot
    sudo botctl logs-follow chat_bot-bot

Если systemctl отвечает Unit … could not be found — имя юнита
расходится с ожидаемым, проверьте systemctl list-units | grep chat.

## Проверки

    ruff check .
    ruff format --check .
    mypy
    pytest -q

## Структура

    chat_bot/
      __main__.py     # точка входа: загрузка .env, логирование, запуск
      bot.py          # BotApp: команды, callbacks меню, диалог с компрессией
      compression.py  # split_point, compress (с retry и cooldown), build_context
      config.py       # Settings.from_env с валидацией
      keyboards.py    # меню /settings
      llm.py          # build_request_kwargs, клиент поверх AsyncOpenAI (RouterAI)
      messages.py     # Message (вынесен для разрыва циклического импорта)
      models.py       # каталог из трёх моделей и их capabilities
      settings.py     # UserSettings: модель, system, reasoning, max_tokens, сжатие
      state.py        # Session и SessionStore: история, lock на пользователя
    tests/            # pytest (asyncio_mode=auto)
    deploy/           # systemd-юнит
    main.py           # альтернативный entry point

## Известные ограничения

- Сессии и история хранятся в памяти: после перезапуска бота они теряются.
- Нет fallback между моделями при ошибках RouterAI (есть только сообщение об ошибке).
- Нет стриминга ответа: пользователь ждёт полный ответ модели.
- Работа с реальным Telegram и RouterAI проверена только тестами, без живого прогона.
