from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import pytest
from unreal_rag.owner.recovery_policy import RecoverySnapshot, decide_recovery

from owner.fixtures.recovery_states import RECOVERY_CASES, snapshot_for


def test_recovery_fixture_matrix_matches_frozen_decisions() -> None:
    for case in RECOVERY_CASES:
        decision = decide_recovery(case.snapshot)
        assert decision.action == case.expected_action, case.name
        assert ("candidate_components_read_only" in decision.allowed_media) is case.candidate_open, case.name
        assert decision.accept_queries is False
        assert decision.accept_new_tasks is False
        assert decision.start_workers is False


def test_recovering_whitelist_is_fail_closed() -> None:
    decision = decide_recovery(snapshot_for("validating"))
    assert decision.allowed_media == frozenset(
        {
            "journal",
            "tasks",
            "current_pointer",
            "pointer_temp",
            "candidate_manifest",
            "candidate_components_read_only",
            "generation_directories_read_only",
        }
    )
    assert "current_generation_components" not in decision.allowed_media
    assert "previous_generation_components" not in decision.allowed_media


@pytest.mark.parametrize(
    "mutate",
    [
        lambda value: replace(value, task_id="other-task"),
        lambda value: replace(value, task_candidate_generation="gen-other"),
        lambda value: replace(value, journal_state_sequence=6),
        lambda value: replace(value, journal_manifest_sha256="0" * 64),
        lambda value: replace(value, journal_build_scope="text"),
        lambda value: replace(value, journal_asset_source_generation="gen-other"),
        lambda value: replace(value, journal_candidate_path_generation="gen-other"),
        lambda value: replace(value, candidate_manifest_state="unsealed"),
        lambda value: replace(value, candidate_path_generation="gen-other"),
    ],
)
def test_authority_mismatch_requires_repair(mutate: Callable[[RecoverySnapshot], RecoverySnapshot]) -> None:
    decision = decide_recovery(mutate(snapshot_for("sealed")))
    assert decision.action == "repair_required"
    assert "candidate_components_read_only" not in decision.allowed_media


def test_sealed_requires_current_to_match_baseline() -> None:
    snapshot = replace(
        snapshot_for("sealed"),
        current_generation="gen-2",
        current_manifest_sha256="b" * 64,
    )
    assert decide_recovery(snapshot).action == "repair_required"


def test_pointer_prepared_requires_baseline_and_recovers_invalid_temp() -> None:
    snapshot = snapshot_for("pointer_prepared")
    assert decide_recovery(replace(snapshot, current_generation=None, current_manifest_sha256=None)).action == "repair_required"
    assert decide_recovery(replace(snapshot, pointer_temp_sha256="0" * 64)).action == "rewrite_pointer_temp_then_replace"
    assert decide_recovery(replace(snapshot, pointer_temp_sha256=None)).action == "rewrite_pointer_temp_then_replace"


def test_pointer_replaced_has_exact_three_way_decision() -> None:
    snapshot = snapshot_for("pointer_replaced")
    assert decide_recovery(snapshot).action == "reread_pointer"
    previous = replace(snapshot, current_generation="gen-1", current_manifest_sha256="a" * 64)
    assert decide_recovery(previous).action == "replace_pointer"
    invalid = replace(snapshot, current_generation="gen-x", current_manifest_sha256="f" * 64)
    assert decide_recovery(invalid).action == "repair_required"


def test_journal_completed_requires_matching_task_terminal_window() -> None:
    snapshot = snapshot_for("journal_completed")
    assert decide_recovery(snapshot).action == "complete_matching_task"
    completed = replace(snapshot, task_status="completed")
    assert decide_recovery(completed).action == "complete_matching_task"
    assert decide_recovery(replace(completed, task_current_generation="gen-other")).action == "repair_required"
    assert decide_recovery(replace(snapshot, task_status="failed")).action == "repair_required"


def test_invalid_digest_and_unknown_state_fail_closed() -> None:
    snapshot = snapshot_for("sealed")
    assert decide_recovery(replace(snapshot, journal_manifest_sha256="z" * 64)).action == "repair_required"
    assert decide_recovery(replace(snapshot, journal_state="unknown")).action == "repair_required"


def test_recovery_snapshot_is_closed_and_immutable() -> None:
    snapshot = snapshot_for("created")
    with pytest.raises((AttributeError, TypeError)):
        snapshot.task_id = "other"  # type: ignore[misc]
