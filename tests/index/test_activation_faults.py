from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess

import pytest
from unreal_rag.index.activation import (
    ActivationCoordinator,
    CurrentPointer,
    CurrentPointerStore,
    validate_activation_candidate,
)
from unreal_rag.index.generation import GenerationLayout
from unreal_rag.index.journal import JournalRecord, JournalStore
from unreal_rag.index.manifest import (
    ComponentManifest,
    GenerationManifest,
    LayerManifest,
    inspect_layer_components,
    write_sealed_manifest,
)
from unreal_rag.owner.service import OwnerLease
from unreal_rag.owner.windows_lock import WindowsOwnerLock
from unreal_rag.tasks.service import OwnerTaskControl

from index.test_journal_transitions import record

D = "d" * 64


def _coordinator_for_test(
    *,
    journals: JournalStore,
    pointers: CurrentPointerStore,
    lease: OwnerLease,
    candidate_validator: Callable[[JournalRecord, CurrentPointer, CurrentPointer | None], int],
) -> tuple[ActivationCoordinator, OwnerTaskControl]:
    control = OwnerTaskControl._from_owner_lease(lease)
    return (
        control.activation_coordinator(
            journals=journals,
            pointers=pointers,
            candidate_validator=candidate_validator,
        ),
        control,
    )


def _sealed_activation_fixture(
    tmp_path: Path,
    *,
    carry_assets: bool = False,
) -> tuple[JournalRecord, CurrentPointer, CurrentPointer, Path]:
    root = tmp_path / "project"
    layout = GenerationLayout.create(root / "generations" / "gen-2", generation_id="gen-2")
    contracts = (D,)
    text_components, text_counts = inspect_layer_components(layout, "text", contracts)
    asset_components, asset_counts = inspect_layer_components(layout, "assets", contracts)

    def layer(
        participation: str,
        components: Mapping[str, ComponentManifest],
        counts: tuple[int, int, int, int],
    ) -> LayerManifest:
        source_generation = "gen-1" if participation == "carry_forward" else None
        source_manifest = "a" * 64 if participation == "carry_forward" else None
        source_components = (
            {name: component.physical_sha256 for name, component in components.items()}
            if participation == "carry_forward"
            else None
        )
        return LayerManifest(
            participation=participation,
            source_generation=source_generation,
            source_manifest_sha256=source_manifest,
            source_component_sha256=source_components,
            candidate_components=components,
            inventory_schema_version=1,
            document_count=counts[0],
            vector_count=counts[1],
            forward_edge_count=counts[2],
            reverse_edge_count=counts[3],
            relationship_contract_id=D,
            contract_ids=contracts,
            config_sha256=D,
            freshness="fresh" if participation == "rebuild" else "unavailable",
            completeness="complete" if participation == "rebuild" else "partial",
            indexed_epoch=0,
            observed_epoch=0,
            clone_algorithm="copy-v1",
            migration_algorithm="generation-rewrite-v1",
        )

    assets_participation = "carry_forward" if carry_assets else "canonical_empty"
    assets_layer = layer(assets_participation, asset_components, asset_counts)
    manifest = GenerationManifest.create(
        generation_id="gen-2",
        project_identity="project:p",
        raw_engine_identity="5.8",
        scope="text",
        baseline_generation="gen-1",
        baseline_manifest_sha256="a" * 64,
        owner_epoch=7,
        text=layer("rebuild", text_components, text_counts),
        assets=assets_layer,
    )
    manifest_sha = write_sealed_manifest(layout, manifest)
    journal = replace(
        record(),
        manifest_sha256=manifest_sha,
        asset_participation=assets_participation,
        asset_source_generation="gen-1" if carry_assets else None,
        asset_source_manifest_sha256="a" * 64 if carry_assets else None,
        text_inventory_sha256=text_components["inventory"].physical_sha256,
        asset_inventory_sha256=asset_components["inventory"].physical_sha256,
        candidate_path="generations/gen-2",
    )
    previous = CurrentPointer(1, "gen-1", "a" * 64, 6, "journal-0", "best_effort")
    candidate = CurrentPointer(1, "gen-2", manifest_sha, 7, "journal-1", "best_effort")
    return journal, previous, candidate, root


def test_current_pointer_prepare_replace_and_reread_are_closed_and_ordered(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="durability"):
        CurrentPointer(1, "gen-2", "b" * 64, 7, "journal-1", "windows_replace_write_through")
    store = CurrentPointerStore(tmp_path)
    assert store.read() is None

    candidate = CurrentPointer(
        schema_version=1,
        generation_id="gen-2",
        manifest_sha256="b" * 64,
        owner_epoch=7,
        journal_id="journal-1",
        durability_level="best_effort",
    )
    prepared = store.prepare(candidate, expected_previous=None)
    assert prepared.path.name == "current.json.tmp"
    assert store.read() is None
    assert store.replace(prepared, expected_previous=None) == candidate
    assert store.reread_and_verify(candidate) == candidate
    assert store.read() == candidate


def test_current_pointer_rejects_stale_baseline_and_corrupt_temp(tmp_path: Path) -> None:
    store = CurrentPointerStore(tmp_path)
    previous = CurrentPointer(1, "gen-1", "a" * 64, 6, "journal-0", "best_effort")
    store.seed_for_test(previous)
    candidate = CurrentPointer(1, "gen-2", "b" * 64, 7, "journal-1", "best_effort")
    prepared = store.prepare(candidate, expected_previous=previous)

    changed = CurrentPointer(1, "gen-x", "f" * 64, 7, "journal-x", "best_effort")
    store.seed_for_test(changed)
    with pytest.raises(ValueError, match="baseline"):
        store.replace(prepared, expected_previous=previous)

    store.seed_for_test(previous)
    prepared.path.write_bytes(b"not canonical")
    with pytest.raises(ValueError, match="digest|canonical"):
        store.replace(prepared, expected_previous=previous)


def test_pointer_temp_is_never_treated_as_current(tmp_path: Path) -> None:
    store = CurrentPointerStore(tmp_path)
    candidate = CurrentPointer(1, "gen-2", "b" * 64, 7, "journal-1", "best_effort")
    store.prepare(candidate, expected_previous=None)
    assert store.read() is None


def test_activation_requires_live_owner_and_persists_fixed_completion_order(tmp_path: Path) -> None:
    journals = JournalStore(tmp_path / "journals")
    current = CurrentPointerStore(tmp_path / "control")
    created = journals.create(record())
    states = [
        "building",
        "validating",
        "sealed",
        "storage_closed",
    ]
    persisted = created
    for index, state in enumerate(states, start=1):
        persisted = journals.transition(
            persisted.journal_id,
            persisted.state,
            state,
            updated_at=f"2026-01-01T00:00:0{index}Z",
        )

    previous = CurrentPointer(1, "gen-1", "a" * 64, 6, "journal-0", "best_effort")
    current.seed_for_test(previous)
    candidate = CurrentPointer(1, "gen-2", "b" * 64, 7, "journal-1", "best_effort")
    lock = WindowsOwnerLock(tmp_path / "locks" / "owner.lock")
    lease = OwnerLease(7, lock)
    coordinator, control = _coordinator_for_test(
        journals=journals,
        pointers=current,
        lease=lease,
        candidate_validator=lambda _journal, _candidate, _previous: 7,
    )
    with pytest.raises(ValueError, match="PROJECT_OWNER_BUSY"):
        coordinator.activate(
            journal_id="journal-1",
            expected_previous=previous,
            candidate=candidate,
            timestamp_provider=lambda: "2026-01-01T00:00:05Z",
        )

    lock.acquire(project_root=tmp_path)
    try:
        completed = coordinator.activate(
            journal_id="journal-1",
            expected_previous=previous,
            candidate=candidate,
            timestamp_provider=lambda: "2026-01-01T00:00:05Z",
        )
    finally:
        control.release()
    assert completed.state == "journal_completed"
    assert completed.state_sequence == 9
    assert current.read() == candidate


@pytest.mark.parametrize(
    "fault_point",
    [
        "pointer_prepare_after_flush",
        "pointer_prepare_after_reread",
        "pointer_replace_after_replace",
        "pointer_replace_after_reread",
    ],
)
def test_pointer_fault_windows_leave_only_old_or_verified_new_current(
    tmp_path: Path,
    fault_point: str,
) -> None:
    previous = CurrentPointer(1, "gen-1", "a" * 64, 6, "journal-0", "best_effort")
    candidate = CurrentPointer(1, "gen-2", "b" * 64, 7, "journal-1", "best_effort")

    def fault(point: str) -> None:
        if point == fault_point:
            raise OSError(f"crash at {point}")

    store = CurrentPointerStore(tmp_path / "control", fault_injector=fault)
    store.seed_for_test(previous)
    try:
        prepared = store.prepare(candidate, expected_previous=previous)
        store.replace(prepared, expected_previous=previous)
    except OSError:
        pass
    recovered = CurrentPointerStore(tmp_path / "control").read()
    assert recovered in {previous, candidate}
    if recovered == candidate:
        assert CurrentPointerStore(tmp_path / "control").reread_and_verify(candidate) == candidate


def test_activation_runs_candidate_validation_before_pointer_prepare(tmp_path: Path) -> None:
    journals = JournalStore(tmp_path / "journals")
    persisted = journals.create(record())
    for index, state in enumerate(
        ("building", "validating", "sealed", "storage_closed"),
        start=1,
    ):
        persisted = journals.transition(
            persisted.journal_id,
            persisted.state,
            state,
            updated_at=f"2026-01-01T00:00:0{index}Z",
        )
    previous = CurrentPointer(1, "gen-1", "a" * 64, 6, "journal-0", "best_effort")
    pointers = CurrentPointerStore(tmp_path / "control")
    pointers.seed_for_test(previous)
    lock = WindowsOwnerLock(tmp_path / "locks" / "owner.lock")
    lock.acquire(project_root=tmp_path)
    try:
        lease = OwnerLease(7, lock)
        coordinator, control = _coordinator_for_test(
            journals=journals,
            pointers=pointers,
            lease=lease,
            candidate_validator=lambda _journal, _candidate, _previous: (_ for _ in ()).throw(
                ValueError("candidate canary failed")
            ),
        )
        with pytest.raises(ValueError, match="canary"):
            coordinator.activate(
                journal_id="journal-1",
                expected_previous=previous,
                candidate=CurrentPointer(1, "gen-2", "b" * 64, 7, "journal-1", "best_effort"),
                timestamp_provider=lambda: "2026-01-01T00:00:05Z",
            )
    finally:
        control.release()
    assert pointers.read() == previous
    assert not pointers.temp_path.exists()
    assert journals.read("journal-1").state == "storage_closed"


def test_activation_rejects_stale_owner_epoch_before_pointer_prepare(tmp_path: Path) -> None:
    journals = JournalStore(tmp_path / "journals")
    persisted = journals.create(record())
    for index, state in enumerate(("building", "validating", "sealed", "storage_closed"), start=1):
        persisted = journals.transition(
            persisted.journal_id,
            persisted.state,
            state,
            updated_at=f"2026-01-01T00:00:0{index}Z",
        )
    previous = CurrentPointer(1, "gen-1", "a" * 64, 6, "journal-0", "best_effort")
    pointers = CurrentPointerStore(tmp_path / "control")
    pointers.seed_for_test(previous)
    lock = WindowsOwnerLock(tmp_path / "locks" / "owner.lock")
    lock.acquire(project_root=tmp_path)
    lease = OwnerLease(99, lock)
    try:
        coordinator, control = _coordinator_for_test(
            journals=journals,
            pointers=pointers,
            lease=lease,
            candidate_validator=lambda _journal, _candidate, _previous: 7,
        )
        with pytest.raises(ValueError, match="epoch|fencing"):
            coordinator.activate(
                journal_id="journal-1",
                expected_previous=previous,
                candidate=CurrentPointer(1, "gen-2", "b" * 64, 7, "journal-1", "best_effort"),
                timestamp_provider=lambda: "2026-01-01T00:00:05Z",
            )
    finally:
        control.release()
    assert pointers.read() == previous
    assert not pointers.temp_path.exists()
    assert journals.read("journal-1").state == "storage_closed"


def test_activation_revalidates_owner_after_candidate_validation_and_before_replace(tmp_path: Path) -> None:
    journals = JournalStore(tmp_path / "journals")
    persisted = journals.create(record())
    for index, state in enumerate(("building", "validating", "sealed", "storage_closed"), start=1):
        persisted = journals.transition(
            persisted.journal_id,
            persisted.state,
            state,
            updated_at=f"2026-01-01T00:00:0{index}Z",
        )
    previous = CurrentPointer(1, "gen-1", "a" * 64, 6, "journal-0", "best_effort")
    candidate = CurrentPointer(1, "gen-2", "b" * 64, 7, "journal-1", "best_effort")
    pointers = CurrentPointerStore(tmp_path / "control")
    pointers.seed_for_test(previous)
    lock = WindowsOwnerLock(tmp_path / "locks" / "owner.lock")
    lock.acquire(project_root=tmp_path)
    lease = OwnerLease(7, lock)

    def release_during_validation(
        _journal: JournalRecord,
        _candidate: CurrentPointer,
        _previous: CurrentPointer | None,
    ) -> int:
        lease.release()
        return 7

    coordinator, _control = _coordinator_for_test(
        journals=journals,
        pointers=pointers,
        lease=lease,
        candidate_validator=release_during_validation,
    )
    with pytest.raises(ValueError, match="PROJECT_OWNER_BUSY"):
        coordinator.activate(
            journal_id="journal-1",
            expected_previous=previous,
            candidate=candidate,
            timestamp_provider=lambda: "2026-01-01T00:00:05Z",
        )
    assert pointers.read() == previous
    assert not pointers.temp_path.exists()
    assert journals.read("journal-1").state == "storage_closed"


def test_activation_rejects_redirected_generations_root(tmp_path: Path) -> None:
    journal, previous, candidate, project_root = _sealed_activation_fixture(tmp_path)
    generations_root = project_root / "generations"
    shutil.rmtree(generations_root)
    outside = tmp_path / "outside"
    outside.mkdir()
    completed = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(generations_root), str(outside)],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        pytest.skip(f"junction creation unavailable: {completed.stderr or completed.stdout}")

    with pytest.raises(ValueError, match="generations root|controlled|escapes project root"):
        validate_activation_candidate(
            journal,
            candidate,
            previous,
            project_root=project_root,
            canary_validator=lambda _root, _manifest: None,
        )


@pytest.mark.parametrize("source_generation", ["../outside", "../../outside", "C:/outside", "/outside", ".", ".."])
def test_activation_rejects_uncontrolled_carry_forward_generation_id(
    tmp_path: Path,
    source_generation: str,
) -> None:
    journal, previous, candidate, project_root = _sealed_activation_fixture(tmp_path, carry_assets=True)
    journal = replace(
        journal,
        baseline_generation=source_generation,
        asset_source_generation=source_generation,
    )
    previous = replace(previous, generation_id=source_generation)
    with pytest.raises(ValueError, match="generation|source|escape"):
        validate_activation_candidate(
            journal,
            candidate,
            previous,
            project_root=project_root,
            canary_validator=lambda _root, _manifest: None,
        )


def test_activation_candidate_reopens_every_carry_forward_source(tmp_path: Path) -> None:
    journal, previous, candidate, project_root = _sealed_activation_fixture(tmp_path, carry_assets=True)
    with pytest.raises((FileNotFoundError, ValueError), match="gen-1|manifest|source|generation"):
        validate_activation_candidate(
            journal,
            candidate,
            previous,
            project_root=project_root,
            canary_validator=lambda _root, _manifest: None,
        )


def test_activation_candidate_validator_reopens_sealed_generation_and_runs_canary(tmp_path: Path) -> None:
    journal, previous, candidate, project_root = _sealed_activation_fixture(tmp_path)
    called: list[str] = []
    validate_activation_candidate(
        journal,
        candidate,
        previous,
        project_root=project_root,
        canary_validator=lambda root, manifest: called.append(f"{root.name}:{manifest.generation_id}"),
    )
    assert called == ["gen-2:gen-2"]

    (project_root / "generations" / "gen-2" / "text" / "lexical" / "tamper.bin").write_bytes(b"tamper")
    with pytest.raises(ValueError, match="components"):
        validate_activation_candidate(
            journal,
            candidate,
            previous,
            project_root=project_root,
            canary_validator=lambda _root, _manifest: None,
        )


def test_activation_candidate_validator_rejects_baseline_and_authority_mismatch(tmp_path: Path) -> None:
    journal, previous, candidate, project_root = _sealed_activation_fixture(tmp_path)
    wrong_previous = CurrentPointer(1, "other", "f" * 64, 6, "journal-x", "best_effort")
    with pytest.raises(ValueError, match="baseline"):
        validate_activation_candidate(
            journal,
            candidate,
            wrong_previous,
            project_root=project_root,
            canary_validator=lambda _root, _manifest: None,
        )

    wrong_candidate = CurrentPointer(1, "gen-2", "f" * 64, 7, "journal-1", "best_effort")
    with pytest.raises(ValueError, match="digest|authority"):
        validate_activation_candidate(
            journal,
            wrong_candidate,
            previous,
            project_root=project_root,
            canary_validator=lambda _root, _manifest: None,
        )
