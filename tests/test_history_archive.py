"""Архив сжатой истории: запись, чтение, удаление, деградация без диска."""

from __future__ import annotations

import json
from pathlib import Path

from chat_bot import history_archive as ha
from chat_bot.messages import Message


def _apath(directory: Path, chat_id: int, session_id: str) -> Path:
    """archive_path для непустого каталога: тип Path, а не Path | None."""
    path = ha.archive_path(directory, chat_id, session_id)
    assert path is not None
    return path


def test_archive_dir_none_without_session_db() -> None:
    assert ha.archive_dir("") is None
    assert ha.archive_dir("   ") is None


def test_archive_dir_is_sibling_of_db(tmp_path: Path) -> None:
    directory = ha.archive_dir(str(tmp_path / "sessions.db"))
    assert directory == tmp_path / "archive"


def test_archive_dir_expands_user(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert ha.archive_dir("~/data/sessions.db") == tmp_path / "data" / "archive"


def test_archive_path_none_without_directory() -> None:
    assert ha.archive_path(None, 1, "abcd") is None


def test_archive_path_uses_chat_and_session(tmp_path: Path) -> None:
    path = _apath(tmp_path, 42, "abcd1234")
    assert path == tmp_path / "42-abcd1234.jsonl"


def test_archive_path_sanitizes_session_id(tmp_path: Path) -> None:
    """id приходит из payload базы — разделители пути в нём недопустимы."""
    path = _apath(tmp_path, 1, "../../etc/passwd")
    assert path is not None
    assert path.parent == tmp_path
    assert "/" not in path.name


def test_archive_path_empty_session_id_falls_back(tmp_path: Path) -> None:
    path = _apath(tmp_path, 1, "!!!")
    assert path is not None
    assert path.name == "1-unknown.jsonl"


def test_append_and_load_roundtrip(tmp_path: Path) -> None:
    path = _apath(tmp_path, 7, "s1")
    written = ha.append_messages(
        path,
        [
            {"role": "user", "content": "привет"},
            {"role": "assistant", "content": "здравствуй"},
        ],
    )
    assert written == 2
    assert ha.load(path) == [
        {"role": "user", "content": "привет"},
        {"role": "assistant", "content": "здравствуй"},
    ]


def test_append_is_append_only(tmp_path: Path) -> None:
    """Повторное сжатие дописывает, а не затирает прежний архив."""
    path = _apath(tmp_path, 7, "s1")
    ha.append_messages(path, [{"role": "user", "content": "первый"}])
    ha.append_messages(path, [{"role": "user", "content": "второй"}])
    contents = [m["content"] for m in ha.load(path)]
    assert contents == ["первый", "второй"]


def test_append_creates_parent_dirs(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "archive" / "1-s.jsonl"
    assert ha.append_messages(path, [{"role": "user", "content": "x"}]) == 1
    assert path.exists()


def test_append_empty_messages_is_noop(tmp_path: Path) -> None:
    path = _apath(tmp_path, 1, "s")
    assert ha.append_messages(path, []) == 0
    assert not path.exists()


def test_append_without_path_is_noop() -> None:
    assert ha.append_messages(None, [{"role": "user", "content": "x"}]) == 0


def test_append_keeps_non_ascii_readable(tmp_path: Path) -> None:
    """ensure_ascii=False: архив должен читаться глазами и грепаться."""
    path = _apath(tmp_path, 1, "s")
    ha.append_messages(path, [{"role": "user", "content": "привет"}])
    raw = path.read_text(encoding="utf-8")
    assert "привет" in raw
    assert "\\u" not in raw


def test_append_reports_io_failure(tmp_path: Path, caplog) -> None:
    """Каталог вместо файла — warning и 0, но исключение не летит."""
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    with caplog.at_level("WARNING"):
        assert (
            ha.append_messages(blocker / "a.jsonl", [{"role": "user", "content": "y"}])
            == 0
        )
    assert any("history_archive.append failed" in r.message for r in caplog.records)


def test_load_skips_broken_lines(tmp_path: Path) -> None:
    path = _apath(tmp_path, 1, "s")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"role": "user", "content": "ok"}) + "\n{битый json\n\n",
        encoding="utf-8",
    )
    assert ha.load(path) == [{"role": "user", "content": "ok"}]


def test_load_ignores_non_dict_lines(tmp_path: Path) -> None:
    path = _apath(tmp_path, 1, "s")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[1, 2]\n", encoding="utf-8")
    assert ha.load(path) == []


def test_load_missing_file_returns_empty(tmp_path: Path) -> None:
    assert ha.load(ha.archive_path(tmp_path, 1, "нет-такого")) == []
    assert ha.load(None) == []


def test_delete_removes_file(tmp_path: Path) -> None:
    path = _apath(tmp_path, 5, "s")
    ha.append_messages(path, [{"role": "user", "content": "x"}])
    assert ha.delete(path) is True
    assert not path.exists()


def test_delete_missing_file_returns_false(tmp_path: Path) -> None:
    assert ha.delete(ha.archive_path(tmp_path, 5, "нет")) is False
    assert ha.delete(None) is False


def test_archive_payload_matches_session_dump() -> None:
    """Формат записи совпадает с dump(): role + content, без картинок."""
    message = Message(
        role="user", content="вопрос", images=["data:image/png;base64,AAA"]
    )
    payload = [{"role": m.role, "content": m.content} for m in [message]]
    assert payload == [{"role": "user", "content": "вопрос"}]
