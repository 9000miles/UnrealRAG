from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from unreal_rag.owner.service import OwnerService
from unreal_rag.owner.state import OwnerEpochState


def test_fresh_empty_project_initialises_and_strictly_increments_epoch(tmp_path: Path) -> None:
    service = OwnerService(tmp_path)
    with service.acquire() as first:
        assert first.owner_epoch == 1
    with service.acquire() as second:
        assert second.owner_epoch == 2


def test_missing_state_in_nonempty_runtime_requires_recovery(tmp_path: Path) -> None:
    runtime = tmp_path / ".rag" / "unreal-rag"
    runtime.mkdir(parents=True)
    (runtime / "current.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        OwnerService(tmp_path).acquire()


def test_corrupt_or_invalid_epoch_requires_recovery(tmp_path: Path) -> None:
    state_path = tmp_path / ".rag" / "unreal-rag" / "owner-state.sqlite"
    state_path.parent.mkdir(parents=True)
    state_path.write_bytes(b"not sqlite")
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        OwnerService(tmp_path).acquire()

    state_path.unlink()
    state = OwnerEpochState(state_path)
    state.initialise()
    with sqlite3.connect(state_path) as connection:
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute("UPDATE owner_state SET owner_epoch = -1 WHERE singleton = 1")
        connection.commit()
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        OwnerService(tmp_path).acquire()


def test_epoch_upper_bound_requires_recovery(tmp_path: Path) -> None:
    state_path = tmp_path / ".rag" / "unreal-rag" / "owner-state.sqlite"
    state = OwnerEpochState(state_path)
    state.initialise()
    with sqlite3.connect(state_path) as connection:
        connection.execute(
            "UPDATE owner_state SET owner_epoch = ? WHERE singleton = 1", ((1 << 63) - 2,)
        )
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        OwnerService(tmp_path).acquire()


def test_schema_comments_cannot_spoof_constraints(tmp_path: Path) -> None:
    state_path = tmp_path / ".rag" / "unreal-rag" / "owner-state.sqlite"
    state_path.parent.mkdir(parents=True)
    with sqlite3.connect(state_path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_metadata(
                singleton INTEGER PRIMARY KEY,
                schema_version INTEGER NOT NULL CHECK(1)
                /* singleton INTEGER PRIMARY KEY CHECK(singleton = 1)
                   schema_version INTEGER NOT NULL CHECK(schema_version = 1) */
            );
            CREATE TABLE owner_state(
                singleton INTEGER PRIMARY KEY,
                owner_epoch INTEGER NOT NULL CHECK(1)
                /* singleton INTEGER PRIMARY KEY CHECK(singleton = 1)
                   owner_epoch INTEGER NOT NULL CHECK(owner_epoch >= 0) */
            );
            INSERT INTO schema_metadata VALUES(1, 1);
            INSERT INTO owner_state VALUES(1, 0);
            """
        )
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        OwnerService(tmp_path).acquire()


def test_schema_without_authoritative_constraints_requires_recovery(tmp_path: Path) -> None:
    state_path = tmp_path / ".rag" / "unreal-rag" / "owner-state.sqlite"
    state_path.parent.mkdir(parents=True)
    with sqlite3.connect(state_path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_metadata(singleton, schema_version);
            CREATE TABLE owner_state(singleton, owner_epoch);
            INSERT INTO schema_metadata VALUES(1, 1);
            INSERT INTO owner_state VALUES(1, 0);
            """
        )
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        OwnerService(tmp_path).acquire()


def test_extra_state_schema_requires_recovery(tmp_path: Path) -> None:
    state_path = tmp_path / ".rag" / "unreal-rag" / "owner-state.sqlite"
    state = OwnerEpochState(state_path)
    state.initialise()
    with sqlite3.connect(state_path) as connection:
        connection.execute("CREATE TABLE unexpected(value TEXT)")
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        OwnerService(tmp_path).acquire()


def test_runtime_reparse_point_is_rejected_before_lock_creation(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    rag = tmp_path / ".rag"
    rag.mkdir()
    runtime_link = rag / "unreal-rag"
    try:
        runtime_link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        OwnerService(tmp_path).acquire()
    assert not (outside / "locks" / "owner.lock").exists()


def test_project_root_reparse_point_is_rejected(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "linked"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        OwnerService(link)


def test_commit_must_survive_close_and_reopen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = OwnerService(tmp_path)
    original = OwnerEpochState.verify_reopened
    monkeypatch.setattr(OwnerEpochState, "verify_reopened", lambda *_: False)
    with pytest.raises(ValueError, match="PROJECT_OWNER_RECOVERY_REQUIRED"):
        service.acquire()
    monkeypatch.setattr(OwnerEpochState, "verify_reopened", original)
