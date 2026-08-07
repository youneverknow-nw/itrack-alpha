"""Защита от второго экземпляра.

Telegram отдаёт обновления по getUpdates ровно одному потребителю. Два
запущенных бота перехватывают соединение друг у друга по кругу, и сообщения
теряются: каждое уходит тому, кто в этот момент выиграл. Симптом — бесконечное
«Conflict: terminated by other getUpdates request».

Блокировка через flock, а не через PID-файл: ядро снимает её само, когда
процесс умирает. Убитый по kill -9 бот не оставит после себя замок, который
придётся удалять руками.
"""

from __future__ import annotations

import fcntl
import logging
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

log = logging.getLogger(__name__)


class AlreadyRunning(RuntimeError):
    def __init__(self, owner: str, path: Path) -> None:
        self.owner = owner
        self.path = path
        super().__init__(f"бот уже запущен (PID {owner})")


@contextmanager
def single_instance(path: Path | str) -> Iterator[Path]:
    """Держит эксклюзивный флок на файле, пока живёт блок.

    Поднимает AlreadyRunning, если замок уже занят другим процессом.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    # Режим "a+", а не "w": иначе файл обрежется до попытки захвата,
    # и мы потеряем PID владельца, которого хотим назвать в ошибке.
    handle = path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.seek(0)
        owner = handle.read().strip() or "неизвестен"
        handle.close()
        raise AlreadyRunning(owner, path) from exc

    handle.seek(0)
    handle.truncate()
    handle.write(str(os.getpid()))
    handle.flush()
    log.debug("замок взят: %s (PID %s)", path, os.getpid())

    try:
        yield path
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()
        # Файл удаляем, но на него не полагаемся: настоящая защита — сам флок,
        # а не наличие файла на диске.
        path.unlink(missing_ok=True)
