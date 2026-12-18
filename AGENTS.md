# AGENTS.md — правила проекта

Этот проект следует единому стандарту Python-проектов в
/home/botuser/bots/. Стандарт и его применение описаны в agent-coder:
agent_coder/rules/project_standard.md.

Файлы-шаблоны (pyproject-snippet.toml, ci-template.yml,
requirements-dev-base.in) — в пакете agent_coder/templates/.
Bootstrap нового проекта: `agent-coder scaffold --project <name>`.

## Если проект ещё не оформлен

При первом открытии проекта в agent-coder (PLAN/ACT) — проверь
наличие и корректность:

- pyproject.toml — секции [project], [tool.pytest.ini_options],
  [tool.ruff], [tool.ruff.lint], [tool.mypy], [tool.coverage.run]
- requirements.in — прод-зависимости
- requirements-dev.in — из agent_coder/templates/requirements-dev-base.in
- requirements-dev.txt — `uv pip compile --universal requirements-dev.in`
- .gitignore — базовый (Python + .env + AGENTS.md)
- tests/ — pytest, asyncio_mode=auto, testpaths=["tests"]
- .github/workflows/ci.yml — из agent_coder/templates/ci-template.yml
- README.md — запуск, структура, известные ограничения
- .venv/ + lock-файлы — пересборка через `uv pip sync`

Если чего-то нет — предложи план (в PLAN) или создай по шаблону
(в ACT). Не переписывай существующие файлы без необходимости:
сначала read, потом edit_file.

## Конвенции

- Python 3.12+, ruff line-length=88, select=E,F,W,I,UP,B,C4,SIM
- Пакет = snake_case от имени проекта
- База dev: ruff, uv, pytest, pytest-asyncio, pytest-cov, mypy (6 шт.)
- mypy — мягкий профиль (files=<пакет>, check_untyped_defs,
  warn_unused_ignores, ignore_missing_imports); ужесточать до strict
  по мере покрытия типами
- CI: ruff check . && ruff format --check . && mypy && pytest -q
  (без знания имени пакета — mypy берёт files из pyproject.toml)
- Перезапуск бота: `sudo systemctl restart <проект>-bot.service`
  или `sudo botctl restart <проект>-bot` (если сервис в `SERVICES` botctl).
  ⚠️ Внутри сервиса `agent-coder-bot` (где работает агент) оба варианта
  падают: в его unit стоит `NoNewPrivileges=true`, из-за чего sudo не может
  поднять права («The "no new privileges" flag is set»). Проверка:
  `grep -E 'NoNewPrivs' /proc/self/status` → `1`. Рабочий обход — `pkill`
  (см. ниже), правильное решение — запускать агента из unit'а без
  `NoNewPrivileges` или дать ему отдельный сервис.
- coverage source — имя пакета, не "app"

## Проверка

В PLAN/ACT доступен tool check_project_standard(workspace) —
детерминированно возвращает список отклонений от стандарта.
В ACT частоту вызова определяет системный промпт agent-coder.

## Что этот файл НЕ описывает

- Специфику домена проекта (платежи, боты, API) — это ваши правила,
  добавьте в этот же файл отдельной секцией.
- Архитектурные решения — в README.md или docs/.

## Специфика домена (chat_bot)

- Telegram-бот на aiogram 3, LLM через OpenAI-совместимый RouterAI
  (`AsyncOpenAI` + `base_url`), 10 моделей в capability-реестре (`chat_bot/models.py`): Claude Haiku/Sonnet/Opus 5.5,
  GPT-6 Luna, GPT-6.1 Terra/Sol, DeepSeek V4.1 Flash / V4 Pro.
  Capabilities (reasoning/vision/tools/web/sampling) — из probe'а
  RouterAI 2026-11-16, см. `docs/PLAN.md` §Известные ограничения.
- Секреты: `BOT_TOKEN`, `ROUTERAI_API_KEY` — из `.env`; в коде и `pyproject.toml`
  их нет. Сервис читает `.env` через `EnvironmentFile=` в unit.
- Unit systemd: `chat-bot.service` (`/etc/systemd/system/chat-bot.service`),
  `SyslogIdentifier=chat-bot`. Эталон для восстановления —
  `deploy/chat-bot.service` (копия реального unit'а + header с шагами
  установки на новой машине).
- Перезапуск: `pkill -9 -f "python -m chat_bot"` → systemd
  (`Restart=on-failure`, `RestartSec=5`) поднимет с новым кодом.
  `systemctl is-active chat-bot` — read-only проверка, работает без sudo.
  ⚠️ `sudo systemctl` / `sudo botctl` из агента **не работают**: агент живёт
  в `agent-coder-bot.service`, где `NoNewPrivileges=true`, а `botuser` — не
  root и в sudoers не входит. Проверка: `grep NoNewPrivs /proc/self/status`
  → `1`. Без `pkill` рестарт делает только root снаружи.
  ✅ `chat-bot` **есть** в `SERVICES` в `/usr/local/bin/botctl` (строка 5),
  так что `sudo botctl restart chat-bot` работает от root / из unit'а без
  `NoNewPrivileges`; проверка списка: `grep -n '^SERVICES' /usr/local/bin/botctl`.
- Кэш каталога моделей: путь задаётся `MODELS_CACHE_DIR` (в unit'е —
  `Environment=MODELS_CACHE_DIR=/var/cache/chat-bot` + `CacheDirectory=chat-bot`;
  systemd создаёт каталог и монтирует writable поверх `ProtectSystem=strict`).
  Пусто — XDG-дефолт `$XDG_CACHE_HOME/chat_bot` или `~/.cache/chat_bot`, что
  **не работает в проде**: `ProtectHome=read-only` даёт `EROFS` на `mkdir`.
  Признак рассинхрона: `WARNING model cache write failed ... (errno 30)`;
  после фикса в логе `model catalog from cache: N` при недоступном API и
  `model catalog source: ...` на старте.
- Имена сессий: автоимя «Сессия N» (`state.auto_session_name`, первая —
  «Основная», занятые номера пропускаются), правка — `/rename [имя]`,
  `/rename` без аргумента, кнопка ✏️ в `/sessions` (`CB_SESSION_RENAME`);
  `/cancel` отменяет ожидание ввода. Лимит `SESSION_NAME_MAX_LEN=40`,
  чистка — `clean_session_name`. Имя — в payload сессии, при восстановлении
  (`storage.restore_chat`) пустое заменяется автоименем.
- Параметры моделей/сжатия — per-user (`chat_bot/settings.py`); дефолты — env
  `DEFAULT_MODEL` / `SUMMARY_MODEL` / `MAX_TOKENS` / `COMPRESSION_ON` /
  `KEEP_RECENT` / `MAX_HISTORY`.
- Архив сжатой истории: `chat_bot/history_archive.py` пишет выброшенные при
  сжатии сообщения в `<каталог SESSION_DB>/archive/<chat_id>-<session_id>.jsonl`.
  Выключен при пустом `SESSION_DB`. `/reset`, `/new` и удаление сессии чистят
  архив (`BotApp._forget_archive`). Поиска по архиву в боте нет.
- `SUMMARY_MIN_CONTEXT_RATIO=1.25` в `compression.py`: окно суммаризатора
  должно быть ≥1.25× порога сжатия, иначе живое сжатие падает в
  context-length. Проверка на старте — `summary_model_problem()`, warning в лог.
- `/start` здоровается по имени: `texts.start_text(model, history, user_name)`
  берёт `message.from_user.first_name`, экранирует и подставляет
  «Привет, <имя>!»; при пустом имени — нейтральное «Привет!». Имя приходит
  из Telegram, в БД не хранится.
- Рендеринг ответа: `formatting.to_telegram_html` конвертирует markdown модели в
  Telegram HTML (код с `class="language-X"`, заголовки, списки, цитаты, курсив,
  ссылки). Курсив подчёркиваниями (`_x_`) НЕ поддерживается — `read_file`,
  `snake_case`, `__init__.py` ломались бы.
- `bot.split_text` режет длинный ответ с учётом HTML: закрывает открытые в чанке
  теги и переоткрывает их в следующем. Без этого один разорванный `<b>` на
  границе давал «can't parse entities», и Telegram отклонял кусок целиком.
- Capabilities: `reasoning` (модель рассуждает) и `reasoning_grading`
  (=`reasoning_effort` & `reasoning_levels`: уровень реально применяется)
  — разные вещи. UI-кнопка `/reasoning` и отправка параметра гейтятся вторым.
  Флаг `reasoning_effort` задан в `models.py` по пробе (`scripts/probe_reasoning.py`),
  а НЕ берётся из `/models` и endpoints: они врут в обе стороны. Единственный
  источник уровней для веба и Telegram — `models.reasoning_levels_for()`.
- Web search: `plugins` уходит ТОЛЬКО через `extra_body` (в top-level kwargs SDK
  падает с `TypeError: unexpected keyword argument 'plugins'`); гейт по
  `caps.web_search`; движок `exa` по умолчанию — `native` в ~16 раз дороже.
- Рассуждения модели: RouterAI отдаёт текст в `message.model_extra["reasoning"]`
  (поля `reasoning_content` в SDK нет). Показ — `show_reasoning` в настройках,
  блок свёрнутый (`<blockquote expandable>`), экранируется без markdown.
- Стиль bash-команд и pre-commit gate — `docs/STYLE.md` + `docs/STYLE_EXAMPLES.md`.
- `check_project_standard` — agent-tool (PLAN/ACT), не CLI и не модуль.

