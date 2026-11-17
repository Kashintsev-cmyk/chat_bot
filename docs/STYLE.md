# STYLE — command formatting canon (v1, chat_bot)

SSOT для стиля bash-блоков в проекте `chat_bot`.
Примеры: `docs/STYLE_EXAMPLES.md`. Адаптировано из onco-rehab STYLE v5
(2026-11-16). Обновляется аддитивно.

## Обязательное

- Каждая команда начинается: `cd /home/botuser/bots/chat_bot || exit 1`
  (в интерактивных блоках — `|| false`).
- Палитра (force-redefine, только для preamble):
  `RED=$'\033[1;31m'` · `GRN=$'\033[1;32m'` · `YEL=$'\033[1;33m'` ·
  `CYN=$'\033[1;36m'` · `MAG=$'\033[1;35m'` · `BLU=$'\033[1;34m'` · `RST=$'\033[0m'`
- Хелперы — только из `~/.local/lib/style.sh`. Свои `ok/err` не заводить.
  Действующие (второе определение в файле, 2-space indent):
  `phase` / `sec` / `ok` / `fail` / `err` / `warn` / `info` / `note` / `kv` /
  `run` / `verdict_ok` / `verdict_fail` / `verdict_warn` /
  `proj_cd` / `require` / `die` / `logcolor`.
  Legacy: `hdr` / `hdrn` (автонумерация через `HDR_N`) / `subhdr` / `sep` / `sep2` / `section`.
- Вход в корень — через `PROJECT` + `proj_cd || exit 1`, не через голый `cd`.
- STEP: `sec "STEP N — ..."` + логика + `ok`/`err` verdict.
- Символы: ✓ ✗ ⚠ · —.
- `set -u` only; без `set -e` / `set -o pipefail`.
- Heredoc для markdown: `cat <<'MARKER'`, чанки ≤25 строк (L68-rev).
- Абсолютные пути. Никаких относительных.
- `grep -icF` для маркеров (case-insensitive, fixed-string).
- Fallback non-TTY: хелперы сами проверяют `[ -t 1 ]`; `echo -e` не нужен.
- Цвета для `hdrn`/`sec`/`phase` — по имени: `cyan` (default), `green`,
  `yellow`, `red`, `blue`, `magenta`. Коды палитры — только в preamble.
- Commit: `git commit -F - <<'EOF' ... EOF` (L167), никогда `-m` многострочный.
- Python-запуски — только из корня проекта с активированным `.venv`
  (см. STYLE_EXAMPLES §Python).

## Anti-patterns (cumulative)

cd-first missing; relative paths; ASCII "===="; missing palette;
STEP without ok/err; fences inside bash; `grep -F` for markers;
`grep -c||echo` (L58); unquoted heredoc (L56); heredoc >25 (L68-rev);
whole-line `grep -oE` for BRIEF (L61); whole-file fence-count (L62);
exact-token DUP discovery (L63); d-findings counter (L64); `\b` in awk (L65);
`"""` inside r""" (L66); trust "grep=0" audit claims (L67);
trust STARTER (NN) as filed-count (L69); trust prior-REJ-rejected claims (L70);
write chunk ID != BRIEF Next (L71); amend with data changes (L74);
milestone record without batch-ID (L75); checker without pos+neg test (L76);
verify and apply with different criteria (L77);
`cmd | head && ok` — rc от `head`, не от `cmd` (L72, случилось 2026-11-16).

L70–L74 — см. `docs/STYLE_EXAMPLES.md` §Backticks, 4-fence, rc, mass-edit.

## Проектные отступления для chat_bot

- Python (`chat_bot/`, `main.py`, `tests/*.py`) — PEP8, docstrings, pytest
  с `tmp_path`; bash-стиль к нему не применяется.
- `scripts/` в проекте **нет**. Pre-commit gate выполняется вручную
  (STYLE_EXAMPLES §Pre-commit gate) и/или в CI.
- `check_project_standard` — **agent-tool** (`check_project_standard(workspace)`),
  не CLI и не модуль. В pre-commit gate не входит; вызывается в PLAN/ACT
  перед финальным отчётом и после правок (AGENTS.md §Проверка).
- PHI-скан из onco-rehab **не применяется**. Вместо него — secrets-скан
  (STYLE_EXAMPLES §Блокирующий чекер).
- Параметры инструментов фиксированы `pyproject.toml`: ruff line-length=88,
  target py312, select `E,F,W,I,UP,B,C4,SIM`, ignore `E501`;
  mypy `files = ["chat_bot"]`; pytest `asyncio_mode=auto`, `testpaths=["tests"]`,
  `addopts = -v --tb=short --strict-markers`.
- Сервис: `deploy/chat-bot.service`, `ExecStart = .venv/bin/python -m chat_bot`,
  `SyslogIdentifier=chat-bot`. Песочница `ProtectSystem=strict` +
  `ReadOnlyPaths` на `chat_bot/` и `.env`; для персистентного состояния
  (SQLite) задан явный `StateDirectory=chat-bot` + `StateDirectoryMode=0700` +
  `ReadWritePaths=/var/lib/chat-bot` — без них запись падает
  (`persist отключён: Read-only file system`).

## Открытые пункты (v1)

- CI гоняет `mypy .`, локально — `mypy chat_bot/`, конфиг — `files=["chat_bot"]`.
  Привести к одному: `mypy chat_bot/` в CI (или `mypy` без аргументов).
- Локальный гейт не включал `ruff format --check .` — добавить (см. CI).
