"""Безопасность файлового инструмента ядра."""

from __future__ import annotations

import pytest

from chat_bot.file_access import MAX_FILE_BYTES, FileAccessError, read_text_file


def _read(path: str, *, user_id: int = 123, enabled: bool = True, root):
    return read_text_file(
        path,
        enabled=enabled,
        requester_id=user_id,
        allowed_user_id=123,
        root=root,
    )


def test_reads_utf8_file_inside_root(tmp_path) -> None:
    (tmp_path / "notes.txt").write_text("Привет, мир", encoding="utf-8")
    assert _read("notes.txt", root=tmp_path) == "Привет, мир"


def test_reads_absolute_path_inside_root(tmp_path) -> None:
    target = tmp_path / "notes.md"
    target.write_text("# Заметки", encoding="utf-8")
    assert _read(str(target), root=tmp_path) == "# Заметки"


@pytest.mark.parametrize(
    ("enabled", "user_id"),
    [(False, 123), (True, 456), (True, None)],
)
def test_denies_when_flag_or_user_does_not_match(tmp_path, enabled, user_id) -> None:
    (tmp_path / "notes.txt").write_text("secret text", encoding="utf-8")
    with pytest.raises(FileAccessError, match="запрещён"):
        read_text_file(
            "notes.txt",
            enabled=enabled,
            requester_id=user_id,
            allowed_user_id=123,
            root=tmp_path,
        )


def test_rejects_parent_traversal(tmp_path) -> None:
    with pytest.raises(FileAccessError, match=r"\.\."):
        _read("../outside.txt", root=tmp_path)


def test_rejects_absolute_path_outside_root(tmp_path) -> None:
    with pytest.raises(FileAccessError, match="только внутри"):
        _read("/etc/passwd", root=tmp_path)


@pytest.mark.parametrize(
    "relative",
    [".env", ".env.production", ".ssh/id_rsa", "config/api_token.txt", "cert.pem"],
)
def test_rejects_secret_paths(tmp_path, relative) -> None:
    target = tmp_path / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("sensitive", encoding="utf-8")
    with pytest.raises(FileAccessError):
        _read(relative, root=tmp_path)


def test_rejects_symlink(tmp_path) -> None:
    target = tmp_path / "outside.txt"
    target.write_text("outside", encoding="utf-8")
    (tmp_path / "link.txt").symlink_to(target)
    with pytest.raises(FileAccessError):
        _read("link.txt", root=tmp_path)


def test_rejects_oversized_file(tmp_path) -> None:
    (tmp_path / "large.txt").write_bytes(b"x" * (MAX_FILE_BYTES + 1))
    with pytest.raises(FileAccessError, match="лимит"):
        _read("large.txt", root=tmp_path)


@pytest.mark.parametrize("payload", [b"\x00binary", b"\xff"])
def test_rejects_non_utf8_or_binary(tmp_path, payload) -> None:
    (tmp_path / "data.txt").write_bytes(payload)
    with pytest.raises(FileAccessError):
        _read("data.txt", root=tmp_path)
