# STYLE_EXAMPLES — как оформлять команды (chat_bot)

Примеры к `docs/STYLE.md` v1. Источник правды — `docs/STYLE.md`.
Факты проекта — сессия 2026-11-16.

## Шапка скрипта (когда появится `scripts/<name>.sh`)

    #!/usr/bin/env bash
    # scripts/<name>.sh — одна строка
    # Стиль: docs/STYLE.md (v1) + docs/STYLE_EXAMPLES.md.
    set -u
    source "${HOME}/.local/lib/style.sh"
    PROJECT="/home/botuser/bots/chat_bot"; export PROJECT
    proj_cd || exit 1
    RC_TOTAL=0

## Шапка отчёта

    phase "chat_bot · session start · $(date '+%Y-%m-%d %H:%M')" cyan
    info "cwd:    $(pwd)"
    info "branch: $(git rev-parse --abbrev-ref HEAD)"

## Скелет проверки

    sec "pytest"
    PY_OUT=$(pytest -q 2>&1); PY_RC=$?
    if [ "$PY_RC" -eq 0 ]; then
        ok "passed"
    else
        err "FAILED (rc=$PY_RC)"
        printf '%s\n' "$PY_OUT" | tail -10 | sed 's/^/    /'
        RC_TOTAL=1
    fi

## Печать без rc-логики

    sec "git log"
    git log --oneline -5 | sed 's/^/  /'

## Финал

    if [ "$RC_TOTAL" -eq 0 ]; then
        verdict_ok   "PASS"
    else
        verdict_fail "FAIL"
    fi
    exit "$RC_TOTAL"

## Anti-patterns

- cd без `|| exit 1`
- относительные пути вместо `${PROJECT}`
- `echo -e` вместо printf
- ASCII `====` вместо `sec`/`phase`
- `git commit -m` с многострочным — только `-F -`
- `RC=$?` через строку после `OUT=$(...)` — `$?` перезапишется
- `cmd | head && ok` — `rc` от `head` (L72, реальный кейс ниже)
- heredoc внутри `if` с отступом — маркер на col 0
- свои `ok/err()` — только `style.sh`
- `zip()` без `strict=` — ruff ругается
- `set -u` + `$var` в `phase "..."` — unbound, экранируй `\$var`
- `find("set -u")` по всему файлу — попадает в комментарии;
  искать точную строку `ln == "set -u"`
- `exit` в блоке для интерактивного shell — только внутри `( … )`
- локальный гейт без `ruff format --check` при CI, который его гоняет

## Блокирующий чекер: позитивный + негативный тест

Любой grep/проверка, блокирующая `git add`/`commit`, обязана иметь в том
же блоке **два** теста: реальный паттерн ловится; безопасный текст — нет.
Иначе ложный стоп → отключение чекера → дыра.

Пример для `chat_bot` (secrets):

    SECRETS_RE='^[[:space:]]*(BOT_TOKEN|ROUTERAI_API_KEY|OPENAI_API_KEY|API_KEY|TOKEN|SECRET|PASSWORD)[[:space:]]*=[[:space:]]*[^[:space:]]+'
    # pos: реальный секрет — должен детектиться
    printf 'BOT_TOKEN=123456:ABC-DEF\n' | grep -qE "$SECRETS_RE" && ok "pos" || err "pos"
    # neg: пустое значение — НЕ должен детектиться
    printf 'BOT_TOKEN=\n' | grep -qE "$SECRETS_RE" && err "neg" || ok "neg"

Anti-patterns (перенос из onco-rehab, актуально и здесь):
- `.gitignore`: `data/**` + `!data/**/manifest.json` — parent excluded →
  re-include no-op. Fix: extension-based (`**/*.webp`), не directory + `!`.
- AGENTS: grep `-F` (substring) + python exact-replace — разные критерии →
  fail. Fix: один критерий (`startswith` / line-prefix) в обоих шагах.

## Дубль правил в шапке

НЕ дублируй. Ссылка:

    # Стиль команд: docs/STYLE.md (v1) + docs/STYLE_EXAMPLES.md.

## Блок для интерактивного shell

Скрипт (`scripts/*.sh`) живёт в своём процессе — `exit` там корректен.
Блок, вставленный в login-shell, с `exit` завершает сессию (`logout`).

Оборачивай в подоболочку:

    ( set -u
      source "${HOME}/.local/lib/style.sh"
      PROJECT="/home/botuser/bots/chat_bot"; export PROJECT
      cd "${PROJECT}" || exit 1
      phase "…" cyan
      sec "…"
      …
      verdict_ok "OK"
    )

`exit` убьёт только подоболочку; `set -u` и `cd` не протекут в сессию.

Правило: отправляя блок в чат/терминал — оборачивай в `( … )`,
если в блоке есть `exit`.

## Pre-commit gate (обязательный порядок, chat_bot)

Перед каждым коммитом, до `git commit`:

1. `ruff check --no-cache .` — весь проект.
2. `ruff format --check .` — **обязательно**: CI гоняет (`.github/workflows/ci.yml`,
   шаг «Ruff (lint + format)»). Без него локальный PASS расходится с CI.
3. `mypy chat_bot/` — **именно `chat_bot/`, не `.`**: `[tool.mypy] files = ["chat_bot"]`,
   `mypy .` переопределяет конфиг. (CI пока гоняет `mypy .` — открытый пункт.)
4. `pytest -q` — все тесты (`asyncio_mode=auto`, `testpaths=["tests"]`).
5. Secrets scan по `git diff --cached` (см. §Блокирующий чекер выше),
   исключая `.env.example` и `tests/**`:
   `git diff --cached -- . ':!.env.example' ':!tests/*' | grep -qE "$SECRETS_RE"`
   — стоп при совпадении.
6. `git status --short` — убедиться, что `.env`, `__pycache__/`, `.venv/`,
   `.mypy_cache/`, `.ruff_cache/`, `*.bak*` не в staged.

`check_project_standard` в этот список **не входит** — это agent-tool,
не CLI. Вызывается в PLAN/ACT до финального отчёта и после правок.

Red = не коммитим. Fix отдельным коммитом `style(...)` / `fix(...)`, не `amend`
в уже запушенное.

## Python-команды: всегда venv + корень проекта

Правило: любой python-запуск — из корня проекта с активированным venv.

    cd /home/botuser/bots/chat_bot || exit 1
    source .venv/bin/activate
    python -m chat_bot          # entry point сервиса (ExecStart)
    pytest -q

Почему:

- `.env` грузится от CWD (`python-dotenv`): запуск из `tests/` или `/tmp`
  даст пустые `BOT_TOKEN` / `ROUTERAI_API_KEY` → ошибка до API.
- `requires-python = ">=3.12"`; `.venv` уже собран под нужную версию.
- `source .env` в bash не заменяет загрузку из кода: кавычки и спецсимволы
  ломают парсинг. В проде .env подставляет `EnvironmentFile=` в unit-файле.
- dev-зависимости — из `requirements-dev.txt` (его же ставит CI):
  после правки `.in` — `uv pip compile --universal requirements-dev.in`
  и `uv pip sync requirements-dev.txt`.

Anti-pattern:

- `find ... | xargs -0 -I {} python3 ...` без venv — молчаливые `ImportError`,
  grep съедает трейсбек, «всё упало тихо».
- `xargs -0 -I` конфликтует (NUL vs line). Использовать:

      find ... -print0 | xargs -0 -P 3 -n 1 sh -c 'source .venv/bin/activate && python "$0"' _ {}

## Backticks в heredoc и 4-fence

### L70 — backticks в heredoc требуют quoted delimiter

Правило: `<<'PY'` (quoted) — bash не парсит содержимое.
`<<PY` (unquoted) — bash раскрывает `$(...)` и backticks → команда ломается.

    # OK: single-quote вокруг PY
    python3 - <<'PY'
    name = 'Базофилы (Ba)'
    print(name)
    PY

    # FAIL: без кавычек — backticks интерпретируются bash
    python3 - <<PY
    name = `Базофилы`
    PY

### L71 — 4-backtick fence для markdown-в-markdown

Правило: если внутри блока нужен **3-backtick**, снаружи — **4-backtick**.

    fence4-open
    cat > doc.md <<'MD'
    fence3-open python
    print("hello")
    fence3-close
    MD
    fence4-close

Ключ: outer fence из 4 backticks закрывается только 4 backticks.
Одинарный fence3 внутри не ломает outer.

Anti-pattern: `cat >> file <<'M'` внутри fence3, где content содержит fence3 →
markdown закрывает внешний блок на первом inner fence → команда попадает
**обрезанной**, append пустой или частичный.

### L72 — rc без пайпа или с pipefail

Правило: `cmd | tail; RC=$?` — `RC` = код `tail`, не `cmd`. Два правильных:

    # A: без пайпа
    OUT=$(cmd); RC=$?
    echo "$OUT" | tail -5

    # B: pipefail
    ( set -o pipefail; cmd | tail -5; RC=$? )

Реальный кейс (chat_bot, 2026-11-16): probe писал

    python -m check_project_standard --help 2>&1 | head -20 && ok "works"

Модуля нет (`No module named check_project_standard`), но `rc` пришёл от
`head` → `ok "works"`. Ложный «успех» в отчёте. Fix:

    CP_OUT=$(python -m check_project_standard --help 2>&1); CP_RC=$?

### L73 — mass-edit: AST или anchored re.sub, не slice

Правило: `s[s.find('def _a('):s.find('def _b(')]` — снесёт всё **между** `_a`
и `_b`, а не только `_a`.

    # FAIL: срезает соседние методы между _chat и _reset
    s = s.replace(s[s.find('def _chat('):s.find('def _reset(')], new_chat)

    # OK A: AST-parse
    tree = ast.parse(s)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == '_chat':
            old = s.splitlines()[node.lineno-1:node.end_lineno]
            s = s.replace('\n'.join(old), new_body, 1)

    # OK B: anchored non-greedy regex
    s = re.sub(r'def _chat\(.*?(?=\ndef )', new_body, s, count=1, flags=re.S)

### L74 — правило применяется к команде, которая его пишет

Правило: если добавляешь **L71 (4-fence)** — внешний блок в ответе с командой
append **обязан** быть в 4-fence, даже если внутри только 3-fence heredoc.
Иначе в самом ответе уже нарушение L71, markdown ломает команду, append пуст.

Правильный способ: писать docs-content через Python (не heredoc), сам Python —
в 4-fence ответа. Inner 3-fence в Python-строке безопасен.
