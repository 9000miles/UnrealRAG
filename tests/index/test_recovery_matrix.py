from __future__ import annotations

from dataclasses import replace

import pytest
from unreal_rag.index.activation import CurrentPointer
from unreal_rag.index.journal import JournalRecord
from unreal_rag.index.manifest import (
    ComponentManifest,
    GenerationManifest,
    LayerManifest,
    canonical_empty_logical_sha256,
)
from unreal_rag.index.recover import (
    RecoveryEvidence,
    RecoveryTaskSnapshot,
    plan_recovery,
    select_recovery_target,
)

DIGEST = "a" * 64
CONTRACT = "b" * 64
STATES = (
    "created",
    "building",
    "validating",
    "sealed",
    "storage_closed",
    "pointer_prepared",
    "pointer_replaced",
    "pointer_reread_verified",
    "journal_completed",
)


def layer(participation: str = "rebuild") -> LayerManifest:
    components = {
        name: ComponentManifest(
            physical_sha256=DIGEST,
            logical_sha256=(
                canonical_empty_logical_sha256(name, 1, (CONTRACT,))
                if participation == "canonical_empty"
                else DIGEST
            ),
            schema_version=1,
            logical_count=0,
        )
        for name in ("lexical", "vector", "relationships", "inventory")
    }
    return LayerManifest(
        participation=participation,
        source_generation=None,
        source_manifest_sha256=None,
        source_component_sha256=None,
        candidate_components=components,
        inventory_schema_version=1,
        document_count=0,
        vector_count=0,
        forward_edge_count=0,
        reverse_edge_count=0,
        relationship_contract_id=CONTRACT,
        contract_ids=(CONTRACT,),
        config_sha256=CONTRACT,
        freshness="fresh",
        completeness="complete",
        indexed_epoch=1,
        observed_epoch=1,
        clone_algorithm="copy-v1",
        migration_algorithm="rewrite-v1",
    )


def manifest() -> GenerationManifest:
    return GenerationManifest.create(
        generation_id="gen-2",
        project_identity="project",
        raw_engine_identity="5.8",
        scope="all",
        baseline_generation="gen-1",
        baseline_manifest_sha256="c" * 64,
        owner_epoch=7,
        text=layer(),
        assets=layer(),
    )


def journal(state: str) -> JournalRecord:
    sequence = STATES.index(state) + 1
    return JournalRecord(
        journal_id="journal-1",
        schema_version=1,
        durability_level="best_effort",
        owner_epoch=7,
        task_id="task-1",
        candidate_generation="gen-2",
        previous_generation="gen-1",
        baseline_generation="gen-1",
        baseline_manifest_sha256="c" * 64,
        build_scope="all",
        text_participation="rebuild",
        asset_participation="rebuild",
        text_source_generation=None,
        asset_source_generation=None,
        text_source_manifest_sha256=None,
        asset_source_manifest_sha256=None,
        state=state,
        state_sequence=sequence,
        manifest_sha256=manifest().manifest_sha256,
        text_inventory_sha256=DIGEST,
        asset_inventory_sha256=DIGEST,
        text_inventory_schema_version=1,
        asset_inventory_schema_version=1,
        candidate_path="generations/gen-2",
        pointer_temp_sha256=DIGEST if sequence >= 6 else None,
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
        last_error_code=None,
    )


def task(state: str, *, cancel_requested: bool = False) -> RecoveryTaskSnapshot:
    status = {
        "created": "queued",
        "building": "running",
        "validating": "validating",
    }.get(state, "activating")
    if state == "journal_completed":
        status = "activating"
    if cancel_requested:
        status = "cancel_requested"
    return RecoveryTaskSnapshot(
        task_id="task-1",
        project_identity="project",
        status=status,
        activation_state=state if status == "activating" else None,
        candidate_generation="gen-2",
        current_generation="gen-1",
        scope="all",
        baseline_generation="gen-1",
        text_participation="rebuild",
        text_source_generation=None,
        asset_participation="rebuild",
        asset_source_generation=None,
    )


def pointer(generation: str) -> CurrentPointer:
    return CurrentPointer(
        schema_version=1,
        generation_id=generation,
        manifest_sha256=manifest().manifest_sha256 if generation == "gen-2" else "c" * 64,
        owner_epoch=7,
        journal_id="journal-1" if generation == "gen-2" else "previous-journal",
        durability_level="best_effort",
    )


def evidence(state: str, *, current: str = "baseline", task_override: RecoveryTaskSnapshot | None = None) -> RecoveryEvidence:
    current_pointer = {
        "baseline": pointer("gen-1"),
        "candidate": pointer("gen-2"),
        "missing": None,
        "third": pointer("gen-3"),
    }[current]
    return RecoveryEvidence(
        task=task_override or task(state),
        journal=journal(state),
        manifest=manifest(),
        current=current_pointer,
        current_corrupt=False,
        pointer_temp_valid=False,
        candidate_sealed=STATES.index(state) >= STATES.index("sealed"),
    )


@pytest.mark.parametrize(
    ("state", "current", "action"),
    [
        ("created", "baseline", "drop_candidate_and_requeue"),
        ("building", "baseline", "quarantine_candidate_and_fail"),
        ("validating", "baseline", "restart_full_validation"),
        ("sealed", "baseline", "validate_sealed_and_close_storage"),
        ("storage_closed", "baseline", "revalidate_and_prepare_pointer"),
        ("pointer_prepared", "baseline", "rewrite_pointer_temp_and_replace"),
        ("pointer_prepared", "candidate", "verify_replaced_pointer"),
        ("pointer_replaced", "baseline", "redo_pointer_replace"),
        ("pointer_replaced", "candidate", "verify_replaced_pointer"),
        ("pointer_reread_verified", "candidate", "complete_journal_then_task"),
        ("journal_completed", "candidate", "complete_task"),
    ],
)
def test_recovery_matrix_uses_real_sequences_and_joint_authority(state: str, current: str, action: str) -> None:
    result = plan_recovery(evidence(state, current=current))
    assert result.action == action
    assert result.expected_state_sequence == STATES.index(state) + 1
    assert result.repair_required is False


def test_pointer_prepared_replace_crash_does_not_require_temp_or_repair() -> None:
    recovered = plan_recovery(evidence("pointer_prepared", current="candidate"))
    assert recovered.action == "verify_replaced_pointer"
    assert recovered.repair_required is False


@pytest.mark.parametrize("state", ["sealed", "storage_closed", "pointer_prepared", "pointer_replaced"])
def test_missing_current_is_repair_when_baseline_exists(state: str) -> None:
    result = plan_recovery(evidence(state, current="missing"))
    assert result.repair_required is True


def test_current_tmp_is_never_independent_authority() -> None:
    baseline = evidence("created", current="baseline")
    with_tmp = replace(baseline, pointer_temp_valid=True)
    assert plan_recovery(baseline) == plan_recovery(with_tmp)


def recovery_task(item: RecoveryEvidence) -> RecoveryTaskSnapshot:
    assert item.task is not None
    return item.task


@pytest.mark.parametrize("field", ["project_identity", "scope", "candidate_generation", "text_participation"])
def test_task_journal_manifest_authority_mismatch_requires_repair(field: str) -> None:
    item = evidence("sealed")
    value = {
        "project_identity": "other-project",
        "scope": "text",
        "candidate_generation": "gen-other",
        "text_participation": "canonical_empty",
    }[field]
    if field == "scope":
        broken_task = replace(
            recovery_task(item),
            scope="text",
            text_participation="rebuild",
            asset_participation="canonical_empty",
        )
    elif field == "text_participation":
        broken_task = replace(
            recovery_task(item),
            scope="assets",
            text_participation="canonical_empty",
            asset_participation="rebuild",
        )
    elif field == "project_identity":
        broken_task = replace(recovery_task(item), project_identity=value)
    else:
        broken_task = replace(recovery_task(item), candidate_generation=value)
    result = plan_recovery(replace(item, task=broken_task))
    assert result.repair_required is True
    assert result.action == "repair_required"


def test_completed_task_before_completed_journal_requires_repair() -> None:
    item = evidence("pointer_reread_verified", current="candidate")
    result = plan_recovery(replace(item, task=replace(recovery_task(item), status="completed")))
    assert result.repair_required is True


def test_recovery_accepts_journal_ahead_task_after_durable_transition() -> None:
    item = evidence("pointer_prepared", current="baseline")
    lagging = replace(recovery_task(item), activation_state="storage_closed")
    assert plan_recovery(replace(item, task=lagging)).action == "rewrite_pointer_temp_and_replace"


def test_recovery_rejects_task_activation_state_ahead_of_journal() -> None:
    item = evidence("storage_closed")
    ahead = replace(recovery_task(item), activation_state="pointer_prepared")
    plan = plan_recovery(replace(item, task=ahead))
    assert plan.repair_required is True
    assert "ahead" in plan.reason


def test_journal_completed_is_idempotent_only_for_matching_task() -> None:
    item = evidence("journal_completed", current="candidate")
    completed = replace(
        recovery_task(item),
        status="completed",
        current_generation="gen-2",
        activation_state=None,
    )
    assert plan_recovery(replace(item, task=completed)).action == "no_op"
    mismatched = replace(completed, current_generation="gen-3")
    assert plan_recovery(replace(item, task=mismatched)).repair_required is True


def test_cancel_boundary_is_fail_closed() -> None:
    before = evidence("storage_closed", task_override=task("storage_closed", cancel_requested=True))
    after = evidence("pointer_prepared", task_override=task("pointer_prepared", cancel_requested=True))
    assert plan_recovery(before).action == "cancel_and_cleanup"
    assert plan_recovery(after).repair_required is True


def test_assets_scope_is_valid_and_legacy_asset_scope_is_rejected() -> None:
    item = evidence("created")
    assets_task = replace(
        recovery_task(item),
        scope="assets",
        text_participation="canonical_empty",
        asset_participation="rebuild",
    )
    assets_manifest = GenerationManifest.create(
        generation_id="gen-2",
        project_identity="project",
        raw_engine_identity="5.8",
        scope="assets",
        baseline_generation="gen-1",
        baseline_manifest_sha256="c" * 64,
        owner_epoch=7,
        text=layer("canonical_empty"),
        assets=layer(),
    )
    assets_journal = replace(
        item.journal,
        build_scope="assets",
        text_participation="canonical_empty",
        manifest_sha256=assets_manifest.manifest_sha256,
    )
    assert plan_recovery(replace(item, task=assets_task, journal=assets_journal, manifest=assets_manifest)).repair_required is False
    with pytest.raises(ValueError, match="scope"):
        replace(assets_task, scope="asset")


def test_selects_unique_highest_legal_sequence_and_quarantines_others() -> None:
    low = evidence("sealed")
    middle = replace(evidence("pointer_prepared"), journal=replace(journal("pointer_prepared"), journal_id="journal-2"))
    high_base = evidence("pointer_reread_verified", current="candidate")
    high = replace(
        high_base,
        journal=replace(high_base.journal, journal_id="journal-3"),
        current=replace(high_base.current, journal_id="journal-3") if high_base.current is not None else None,
    )
    selected = select_recovery_target((low, middle, high))
    assert selected.selected is high
    assert selected.repair_required is False
    assert set(selected.quarantine_identities) == {("journal-1", "gen-2"), ("journal-2", "gen-2")}


def test_highest_sequence_tie_requires_repair_and_invalid_high_does_not_win() -> None:
    valid = evidence("pointer_prepared")
    tied = replace(valid, journal=replace(valid.journal, journal_id="journal-2"))
    assert select_recovery_target((valid, tied)).repair_required is True

    invalid_high_base = evidence("pointer_reread_verified", current="third")
    invalid_high = replace(
        invalid_high_base,
        journal=replace(invalid_high_base.journal, journal_id="journal-invalid", candidate_generation="gen-invalid"),
    )
    selected = select_recovery_target((valid, invalid_high))
    assert selected.selected is valid
    assert selected.repair_required is False


def test_duplicate_stable_candidate_identity_is_deduplicated_or_repaired() -> None:
    winner = evidence("pointer_prepared")
    selected = select_recovery_target((winner, replace(winner)))
    assert selected.selected == winner
    assert selected.quarantine_identities == ()
    contradictory = replace(winner, pointer_temp_valid=True)
    assert select_recovery_target((winner, contradictory)).repair_required is True


def test_selection_keeps_generation_in_quarantine_identity() -> None:
    low = evidence("sealed")
    high_base = evidence("pointer_prepared")
    assert high_base.manifest is not None and high_base.task is not None
    high_manifest = replace(high_base.manifest, generation_id="gen-high")
    high = replace(
        high_base,
        journal=replace(
            high_base.journal,
            candidate_generation="gen-high",
            manifest_sha256=high_manifest.manifest_sha256,
        ),
        manifest=high_manifest,
        task=replace(high_base.task, candidate_generation="gen-high"),
    )
    selection = select_recovery_target((low, high))
    assert selection.selected == high
    assert selection.quarantine_identities == (("journal-1", "gen-2"),)


@pytest.mark.parametrize(
    ("state", "temp_valid", "action"),
    [
        ("sealed", False, "validate_sealed_and_close_storage"),
        ("storage_closed", False, "revalidate_and_prepare_pointer"),
        ("pointer_prepared", False, "rewrite_pointer_temp_and_replace"),
        ("pointer_prepared", True, "replace_prepared_pointer"),
        ("pointer_replaced", False, "redo_pointer_replace"),
    ],
)
def test_initial_generation_allows_missing_current_until_replaced(state: str, temp_valid: bool, action: str) -> None:
    item = evidence(state, current="missing")
    assert item.manifest is not None and item.task is not None
    initial_manifest = replace(item.manifest, baseline_generation=None, baseline_manifest_sha256=None)
    initial = replace(
        item,
        task=replace(item.task, baseline_generation=None, current_generation=None),
        journal=replace(
            item.journal,
            previous_generation=None,
            baseline_generation=None,
            baseline_manifest_sha256=None,
            manifest_sha256=initial_manifest.manifest_sha256,
        ),
        manifest=initial_manifest,
        pointer_temp_valid=temp_valid,
    )
    result = plan_recovery(initial)
    assert result.repair_required is False
    assert result.action == action
