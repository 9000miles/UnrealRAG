from __future__ import annotations

from pathlib import Path

from unreal_rag.index.activation import CurrentPointer, CurrentPointerStore
from unreal_rag.index.gc import GenerationReferences
from unreal_rag.owner.service import OwnerService

D = "d" * 64


def test_gc_requires_owner_lock_and_protects_every_reference(tmp_path: Path) -> None:
    project = tmp_path / "project"
    generations = project / "generations"
    generations.mkdir(parents=True)
    for generation in ("current", "reader", "receipt", "journal", "task", "backup", "carry", "free"):
        (generations / generation).mkdir()
    control = OwnerService(project).acquire_task_control()
    pointers = CurrentPointerStore(project)
    current = CurrentPointer(1, "current", D, control.decisions.owner_epoch, "j", "best_effort")
    pointers.seed_for_test(current)
    readers = control.reader_leases(pointers)

    with readers.acquire_generation(current=CurrentPointer(1, "reader", D, current.owner_epoch, "jr", "best_effort")):
        references = GenerationReferences(
            receipts=frozenset({"receipt"}),
            journals=frozenset({"journal"}),
            tasks=frozenset({"task"}),
            backups=frozenset({"backup"}),
            carry_sources=frozenset({"carry"}),
        )
        result = control.garbage_collector(
            generations_root=generations,
            pointers=pointers,
            readers=readers,
        ).collect(references=references, eligible={"current", "reader", "receipt", "journal", "task", "backup", "carry", "free"})

    assert result.deleted == ("free",)
    assert set(result.protected) == {"current", "reader", "receipt", "journal", "task", "backup", "carry"}
    assert not (generations / "free").exists()
    assert all((generations / name).is_dir() for name in result.protected)
    control.release()


def test_gc_race_with_new_reader_is_serialized_by_owner_decision_lock(tmp_path: Path) -> None:
    project = tmp_path / "project"
    generations = project / "generations"
    (generations / "old").mkdir(parents=True)
    control = OwnerService(project).acquire_task_control()
    pointers = CurrentPointerStore(project)
    pointers.seed_for_test(CurrentPointer(1, "current", D, control.decisions.owner_epoch, "j", "best_effort"))
    readers = control.reader_leases(pointers)
    raced_leases = []

    def acquire_racing_reader(generation: str) -> None:
        raced_leases.append(
            readers.acquire_generation(
                current=CurrentPointer(1, generation, D, control.decisions.owner_epoch, "jr", "best_effort")
            )
        )

    gc = control.garbage_collector(generations_root=generations, pointers=pointers, readers=readers)
    result = gc.collect(
        references=GenerationReferences(),
        eligible={"old"},
        before_delete=acquire_racing_reader,
    )

    assert result.deleted == ()
    assert result.protected == ("old",)
    assert (generations / "old").is_dir()
    assert readers.count("old") == 1
    raced_leases[0].release()
    control.release()
