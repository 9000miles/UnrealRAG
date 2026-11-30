from __future__ import annotations

import json
import multiprocessing
import time
from pathlib import Path

import pytest
from unreal_rag.owner.windows_lock import WindowsOwnerLock


def _hold_lock(path: str, ready: multiprocessing.Queue[str]) -> None:
    lock = WindowsOwnerLock(Path(path))
    lock.acquire()
    ready.put("ready")
    time.sleep(1.0)
    lock.release()


def test_two_processes_cannot_hold_owner_lock(tmp_path: Path) -> None:
    lock_path = tmp_path / "owner.lock"
    ready: multiprocessing.Queue[str] = multiprocessing.Queue()
    process = multiprocessing.Process(target=_hold_lock, args=(str(lock_path), ready))
    process.start()
    assert ready.get(timeout=5) == "ready"
    contender = WindowsOwnerLock(lock_path)
    with pytest.raises(ValueError, match="PROJECT_OWNER_BUSY"):
        contender.acquire()
    process.join(timeout=5)
    assert process.exitcode == 0


def test_native_handle_denies_shared_read_write_and_delete(tmp_path: Path) -> None:
    lock_path = tmp_path / "owner.lock"
    lock = WindowsOwnerLock(lock_path)
    lock.acquire()
    try:
        with pytest.raises(PermissionError):
            lock_path.open("rb")
        with pytest.raises(PermissionError):
            lock_path.open("r+b")
        with pytest.raises(PermissionError):
            lock_path.unlink()
    finally:
        lock.release()


def test_lock_diagnostics_are_not_authority(tmp_path: Path) -> None:
    lock_path = tmp_path / "owner.lock"
    lock_path.write_text(json.dumps({"pid": 1, "owner_epoch": 999}), encoding="utf-8")
    lock = WindowsOwnerLock(lock_path)
    lock.acquire()
    with pytest.raises(ValueError, match="PROJECT_OWNER_NOT_HELD"):
        lock.read_diagnostics()
    lock.write_diagnostics(owner_epoch=3)
    diagnostics = lock.read_diagnostics()
    lock.release()
    assert diagnostics["owner_epoch"] == 3
    assert diagnostics["schema_version"] == 1


def test_sleep_and_elapsed_time_do_not_release_live_lock(tmp_path: Path) -> None:
    lock_path = tmp_path / "owner.lock"
    first = WindowsOwnerLock(lock_path)
    first.acquire()
    time.sleep(0.02)
    with pytest.raises(ValueError, match="PROJECT_OWNER_BUSY"):
        WindowsOwnerLock(lock_path).acquire()
    first.release()
