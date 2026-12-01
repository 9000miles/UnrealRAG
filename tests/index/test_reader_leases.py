from __future__ import annotations

from pathlib import Path

from unreal_rag.index.activation import CurrentPointer, CurrentPointerStore
from unreal_rag.owner.service import OwnerService

D = "d" * 64


def _control(tmp_path: Path):
    project = tmp_path / "project"
    project.mkdir()
    return project, OwnerService(project).acquire_task_control()


def test_query_lease_pins_generation_across_activation(tmp_path: Path) -> None:
    project, control = _control(tmp_path)
    pointers = CurrentPointerStore(project)
    first = CurrentPointer(1, "g1", D, control.decisions.owner_epoch, "j1", "best_effort")
    second = CurrentPointer(1, "g2", D, control.decisions.owner_epoch, "j2", "best_effort")
    pointers.seed_for_test(first)
    readers = control.reader_leases(pointers)

    with readers.acquire() as lease:
        prepared = pointers.prepare(second, expected_previous=first)
        pointers.replace(prepared, expected_previous=first)
        assert lease.generation_id == "g1"
        assert lease.pointer == first
        assert readers.count("g1") == 1
        with readers.acquire() as later:
            assert later.generation_id == "g2"

    assert readers.count("g1") == 0
    control.release()


def test_reader_lease_release_is_idempotent_and_owner_fenced(tmp_path: Path) -> None:
    project, control = _control(tmp_path)
    pointers = CurrentPointerStore(project)
    pointers.seed_for_test(CurrentPointer(1, "g1", D, control.decisions.owner_epoch, "j1", "best_effort"))
    readers = control.reader_leases(pointers)
    lease = readers.acquire()
    lease.release()
    lease.release()
    assert readers.count("g1") == 0

    control.release()
    try:
        readers.acquire()
    except ValueError as exc:
        assert "PROJECT_OWNER_BUSY" in str(exc)
    else:
        raise AssertionError("released Owner must fence new query leases")
