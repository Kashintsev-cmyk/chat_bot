"""Безопасное read-only чтение текстовых файлов для ядра бота."""

from __future__ import annotations

import os
import stat
from pathlib import Path, PurePosixPath

HOME_ROOT = Path("/home/botuser/bots")
MAX_FILE_BYTES = 128_000

_BLOCKED_DIRS = {
    ".aws",
    ".azure",
    ".docker",
    ".gnupg",
    ".kube",
    ".ssh",
}
_BLOCKED_NAMES = {
    ".netrc",
    ".npmrc",
    ".pypirc",
    "authorized_keys",
    "id_ed25519",
    "id_rsa",
}
_BLOCKED_SUFFIXES = {".key", ".pem", ".p12", ".pfx"}


class FileAccessError(ValueError):
    """Запрошенный файл недоступен для безопасного чтения."""


def _relative_parts(path: str, root: Path) -> tuple[str, ...]:
    if not path or "\x00" in path:
        raise FileAccessError("Укажите путь к файлу.")

    # Обрабатываем и Windows-разделители, чтобы ".." нельзя было скрыть ими.
    normalized = path.replace("\\", "/")
    if ".." in normalized.split("/"):
        raise FileAccessError("Переходы через '..' запрещены.")

    candidate = Path(normalized)
    if candidate.is_absolute():
        try:
            relative = candidate.relative_to(root)
        except ValueError:
            raise FileAccessError(f"Чтение разрешено только внутри {root}.") from None
    else:
        relative = candidate

    parts = PurePosixPath(relative.as_posix()).parts
    if not parts or parts == (".",):
        raise FileAccessError("Нужен путь к файлу, а не к каталогу.")
    return tuple(part for part in parts if part not in ("", "."))


def _is_sensitive(parts: tuple[str, ...]) -> bool:
    lowered = tuple(part.lower() for part in parts)
    if any(part in _BLOCKED_DIRS for part in lowered):
        return True

    name = lowered[-1]
    if name in _BLOCKED_NAMES or name.startswith(".env"):
        return True
    if PurePosixPath(name).suffix in _BLOCKED_SUFFIXES:
        return True
    return any(
        marker in name for marker in ("secret", "credential", "password", "token")
    )


def read_text_file(
    path: str,
    *,
    enabled: bool,
    requester_id: int | None,
    allowed_user_id: int | None,
    root: Path = HOME_ROOT,
) -> str:
    """Прочитать UTF-8 файл, если флаг включён и совпал Telegram ID.

    Открытие каждого сегмента с O_NOFOLLOW не позволяет пройти через симлинк.
    Функция не создаёт, не изменяет и не удаляет файлы.
    """
    if not enabled or allowed_user_id is None or requester_id != allowed_user_id:
        raise FileAccessError("Файловый доступ запрещён.")

    parts = _relative_parts(path, root)
    if _is_sensitive(parts):
        raise FileAccessError("Чтение этого пути запрещено.")

    nofollow = getattr(os, "O_NOFOLLOW", 0)
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    descriptors: list[int] = []
    try:
        current_fd = os.open(root, os.O_RDONLY | directory_flag | nofollow)
        descriptors.append(current_fd)

        for part in parts[:-1]:
            current_fd = os.open(
                part,
                os.O_RDONLY | directory_flag | nofollow,
                dir_fd=current_fd,
            )
            descriptors.append(current_fd)

        file_fd = os.open(
            parts[-1],
            os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0),
            dir_fd=current_fd,
        )
        descriptors.append(file_fd)

        metadata = os.fstat(file_fd)
        if not stat.S_ISREG(metadata.st_mode):
            raise FileAccessError("Разрешено читать только обычные файлы.")
        if metadata.st_size > MAX_FILE_BYTES:
            raise FileAccessError(f"Файл превышает лимит чтения {MAX_FILE_BYTES} байт.")

        with os.fdopen(os.dup(file_fd), "rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise FileAccessError(f"Файл превышает лимит чтения {MAX_FILE_BYTES} байт.")
        if b"\x00" in data:
            raise FileAccessError("Бинарные файлы читать нельзя.")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise FileAccessError(
                "Файл должен быть текстом в кодировке UTF-8."
            ) from None
    except FileAccessError:
        raise
    except OSError:
        raise FileAccessError("Файл не найден или недоступен для чтения.") from None
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)
