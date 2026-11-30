from __future__ import annotations

from dataclasses import dataclass, replace

from unreal_rag.owner.recovery_policy import RecoverySnapshot


@dataclass(frozen=True, slots=True)
class RecoveryCase:
    name: str
    snapshot: RecoverySnapshot
    expected_action: str
    candidate_open: bool = False


def snapshot_for(state: str, *, task_status: str | None = None) -> RecoverySnapshot:
    status_by_state = {
        "created": "queued",
        "building": "running",
        "validating": "validating",
        "sealed": "activating",
        "storage_closed": "activating",
        "pointer_prepared": "activating",
        "pointer_replaced": "activating",
        "pointer_reread_verified": "activating",
        "journal_completed": "activating",
    }
    sealed = state in {
        "sealed",
        "storage_closed",
        "pointer_prepared",
        "pointer_replaced",
        "pointer_reread_verified",
        "journal_completed",
    }
    current_is_candidate = state in {"pointer_replaced", "pointer_reread_verified", "journal_completed"}
    return RecoverySnapshot(
        task_id="task-1",
        journal_task_id="task-1",
        task_status=task_status or status_by_state[state],
        task_candidate_generation="gen-2",
        task_current_generation="gen-2" if state == "journal_completed" else None,
        journal_state=state,
        journal_state_sequence=7,
        highest_journal_state_sequence=7,
        journal_candidate_generation="gen-2",
        journal_manifest_sha256="b" * 64,
        journal_baseline_generation="gen-1",
        journal_baseline_manifest_sha256="a" * 64,
        journal_build_scope="all",
        journal_text_participation="rebuild",
        journal_asset_participation="carry_forward",
        journal_text_source_generation=None,
        journal_text_source_manifest_sha256=None,
        journal_asset_source_generation="gen-1",
        journal_asset_source_manifest_sha256="a" * 64,
        journal_candidate_path_generation="gen-2",
        journal_pointer_temp_sha256="c" * 64 if state in {"pointer_prepared", "pointer_replaced"} else None,
        current_generation="gen-2" if current_is_candidate else "gen-1",
        current_manifest_sha256="b" * 64 if current_is_candidate else "a" * 64,
        candidate_manifest_state="sealed" if sealed else "unsealed",
        candidate_manifest_generation="gen-2",
        candidate_manifest_sha256="b" * 64,
        candidate_manifest_build_scope="all",
        candidate_text_participation="rebuild",
        candidate_asset_participation="carry_forward",
        candidate_text_source_generation=None,
        candidate_text_source_manifest_sha256=None,
        candidate_asset_source_generation="gen-1",
        candidate_asset_source_manifest_sha256="a" * 64,
        candidate_path_generation="gen-2",
        pointer_temp_sha256="c" * 64 if state in {"pointer_prepared", "pointer_replaced"} else None,
    )


RECOVERY_CASES = (
    RecoveryCase("created", snapshot_for("created"), "discard_candidate_and_requeue"),
    RecoveryCase("building", snapshot_for("building"), "quarantine_candidate_and_fail_task"),
    RecoveryCase("validating", snapshot_for("validating"), "validate_candidate_from_start", True),
    RecoveryCase("sealed", snapshot_for("sealed"), "verify_sealed_candidate", True),
    RecoveryCase("storage_closed", snapshot_for("storage_closed"), "prepare_pointer"),
    RecoveryCase("pointer_prepared", snapshot_for("pointer_prepared"), "replace_pointer"),
    RecoveryCase("pointer_replaced_candidate", snapshot_for("pointer_replaced"), "reread_pointer"),
    RecoveryCase(
        "pointer_replaced_previous",
        replace(
            snapshot_for("pointer_replaced"),
            current_generation="gen-1",
            current_manifest_sha256="a" * 64,
        ),
        "replace_pointer",
    ),
    RecoveryCase("pointer_reread_verified", snapshot_for("pointer_reread_verified"), "complete_journal_then_task"),
    RecoveryCase("journal_completed", snapshot_for("journal_completed"), "complete_matching_task"),
)
