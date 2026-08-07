"""Тесты защиты от второго экземпляра."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

from bot.lock import AlreadyRunning, single_instance


def test_second_lock_is_refused(tmp_path):
    path = tmp_path / "bot.lock"
    with single_instance(path):
        with pytest.raises(AlreadyRunning):
            with single_instance(path):
                pass


def test_refusal_names_the_owner_pid(tmp_path):
    path = tmp_path / "bot.lock"
    with single_instance(path):
        with pytest.raises(AlreadyRunning) as excinfo:
            with single_instance(path):
                pass

    assert excinfo.value.owner == str(os.getpid())


def test_lock_is_released_on_exit(tmp_path):
    path = tmp_path / "bot.lock"
    with single_instance(path):
        pass
    with single_instance(path):  # второй заход обязан пройти
        pass


def test_lock_is_released_when_the_block_raises(tmp_path):
    path = tmp_path / "bot.lock"
    with pytest.raises(ZeroDivisionError):
        with single_instance(path):
            1 / 0

    with single_instance(path):
        pass


def test_different_paths_do_not_conflict(tmp_path):
    with single_instance(tmp_path / "a.lock"):
        with single_instance(tmp_path / "b.lock"):
            pass


def test_missing_directory_is_created(tmp_path):
    path = tmp_path / "data" / "nested" / "bot.lock"
    with single_instance(path):
        assert path.exists()


def test_stale_lock_file_does_not_block(tmp_path):
    """Файл, оставшийся от убитого процесса, не должен мешать запуску.

    Настоящая защита — сам флок, а его ядро снимает вместе с процессом.
    Поэтому даже kill -9 не оставляет замка, который надо чистить руками.
    """
    path = tmp_path / "bot.lock"
    path.write_text("999999", encoding="utf-8")  # PID, которого давно нет

    with single_instance(path):
        assert path.read_text(encoding="utf-8") == str(os.getpid())


def test_lock_survives_across_processes(tmp_path):
    """Главный сценарий: второй запуск из соседней вкладки терминала."""
    path = tmp_path / "bot.lock"
    project = os.fspath(tmp_path.parent)

    script = textwrap.dedent(
        f"""
        import sys
        sys.path.insert(0, {os.fspath(os.getcwd())!r})
        from bot.lock import AlreadyRunning, single_instance
        try:
            with single_instance({os.fspath(path)!r}):
                print("ЗАХВАЧЕН")
        except AlreadyRunning as exc:
            print(f"ЗАНЯТ {{exc.owner}}")
        """
    )

    with single_instance(path):
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, timeout=30
        )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"ЗАНЯТ {os.getpid()}"
