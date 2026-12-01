from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from unreal_rag.index.activation import CurrentPointer
from unreal_rag.index.journal import JournalRecord
from unreal_rag.index.manifest import GenerationManifest

_STATES = (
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
_PARTICIPATIONS = frozenset({"rebuild", "carry_forward", "canonical_empty"})
_TASK_STATUSES = frozenset(
    {"queued", "running", "validating", "activating", "cancel_requested", "completed", "failed", "cancelled"}
)


@dataclass(frozen=True, slots=True)
class RecoveryTaskSnapshot:
    task_id: str
    project_identity: str
    status: str
    activation_state: str | None
    candidate_generation: str
    current_generation: str | None
    scope: str
    baseline_generation: str | None
    text_participation: str
    text_source_generation: str | None
    asset_participation: str
    asset_source_generation: str | None

    def __post_init__(self) -> None:
        if not all(
            isinstance(value, str) and value
            for value in (self.task_id, self.project_identity, self.candidate_generation)
        ):
            raise ValueError("recovery task identities must be non-empty")
        if self.status not in _TASK_STATUSES:
            raise ValueError("recovery task status is invalid")
        if self.activation_state is not None and self.activation_state not in _STATES:
            raise ValueError("recovery task activation state is invalid")
        if self.scope not in {"all", "text", "assets"}:
            raise ValueError("recovery task scope is invalid")
        if self.text_participation not in _PARTICIPATIONS or self.asset_participation not in _PARTICIPATIONS:
            raise ValueError("recovery task participation is invalid")
        if self.scope == "all" and (self.text_participation, self.asset_participation) != ("rebuild", "rebuild"):
            raise ValueError("recovery task scope participation mismatch")
        if self.scope == "text" and (
            self.text_participation != "rebuild" or self.asset_participation == "rebuild"
        ):
            raise ValueError("recovery task scope participation mismatch")
        if self.scope == "assets" and (
            self.asset_participation != "rebuild" or self.text_participation == "rebuild"
        ):
            raise ValueError("recovery task scope participation mismatch")
        for participation, source in (
            (self.text_participation, self.text_source_generation),
            (self.asset_participation, self.asset_source_generation),
        ):
            if participation == "carry_forward":
                if self.baseline_generation is None or source != self.baseline_generation:
                    raise ValueError("recovery task carry-forward provenance is invalid")
            elif source is not None:
                raise ValueError("recovery task non-carry layer forbids source generation")


@dataclass(frozen=True, slots=True)
class RecoveryEvidence:
    task: RecoveryTaskSnapshot | None
    journal: JournalRecord
    manifest: GenerationManifest | None
    current: CurrentPointer | None
    current_corrupt: bool
    pointer_temp_valid: bool
    candidate_sealed: bool

    def __post_init__(self) -> None:
        if not isinstance(self.current_corrupt, bool) or not isinstance(self.pointer_temp_valid, bool):
            raise TypeError("recovery pointer evidence flags must be bool")
        if not isinstance(self.candidate_sealed, bool):
            raise TypeError("candidate_sealed must be bool")


@dataclass(frozen=True, slots=True)
class RecoveryPlan:
    journal_id: str
    generation_id: str
    action: str
    expected_state_sequence: int
    reason: str
    repair_required: bool = False


@dataclass(frozen=True, slots=True)
class RecoverySelection:
    selected: RecoveryEvidence | None
    quarantine_identities: tuple[tuple[str, str], ...]
    repair_required: bool
    reason: str


def _repair(evidence: RecoveryEvidence, reason: str) -> RecoveryPlan:
    return RecoveryPlan(
        journal_id=evidence.journal.journal_id,
        generation_id=evidence.journal.candidate_generation,
        action="repair_required",
        expected_state_sequence=evidence.journal.state_sequence,
        reason=reason,
        repair_required=True,
    )


def _pointer_kind(evidence: RecoveryEvidence) -> str:
    if evidence.current_corrupt:
        return "corrupt"
    current = evidence.current
    if current is None:
        return "missing"
    journal = evidence.journal
    manifest = evidence.manifest
    if (
        current.generation_id == journal.candidate_generation
        and current.manifest_sha256 == journal.manifest_sha256
        and current.owner_epoch == journal.owner_epoch
        and current.journal_id == journal.journal_id
        and manifest is not None
        and current.manifest_sha256 == manifest.manifest_sha256
    ):
        return "candidate"
    if current.generation_id == journal.baseline_generation and current.manifest_sha256 == journal.baseline_manifest_sha256:
        return "baseline"
    return "third"


def _authority_error(evidence: RecoveryEvidence) -> str | None:
    journal = evidence.journal
    task = evidence.task
    manifest = evidence.manifest
    if journal.state not in _STATES or journal.state_sequence != _STATES.index(journal.state) + 1:
        return "journal state authority is invalid"
    if task is None:
        return "recovery task is missing"
    if manifest is None:
        return "candidate manifest is missing"
    if (
        task.task_id != journal.task_id
        or task.project_identity != manifest.project_identity
        or task.candidate_generation != journal.candidate_generation
        or manifest.generation_id != journal.candidate_generation
        or task.scope != journal.build_scope
        or manifest.scope != journal.build_scope
        or task.baseline_generation != journal.baseline_generation
        or manifest.baseline_generation != journal.baseline_generation
        or manifest.baseline_manifest_sha256 != journal.baseline_manifest_sha256
        or manifest.owner_epoch != journal.owner_epoch
        or manifest.manifest_sha256 != journal.manifest_sha256
    ):
        return "task, journal, and manifest authority mismatch"
    layer_values = (
        (
            task.text_participation,
            task.text_source_generation,
            journal.text_participation,
            journal.text_source_generation,
            manifest.text.participation,
            manifest.text.source_generation,
            journal.text_source_manifest_sha256,
            manifest.text.source_manifest_sha256,
        ),
        (
            task.asset_participation,
            task.asset_source_generation,
            journal.asset_participation,
            journal.asset_source_generation,
            manifest.assets.participation,
            manifest.assets.source_generation,
            journal.asset_source_manifest_sha256,
            manifest.assets.source_manifest_sha256,
        ),
    )
    for task_part, task_source, journal_part, journal_source, manifest_part, manifest_source, journal_sha, manifest_sha in layer_values:
        if (
            task_part != journal_part
            or journal_part != manifest_part
            or task_source != journal_source
            or journal_source != manifest_source
            or journal_sha != manifest_sha
        ):
            return "layer recovery provenance mismatch"
    expected_status = {
        "created": "queued",
        "building": "running",
        "validating": "validating",
    }.get(journal.state, "activating")
    if journal.state == "journal_completed":
        if task.status not in {"activating", "completed"}:
            return "journal completion task state mismatch"
    elif task.status == "cancel_requested":
        pass
    elif task.status != expected_status:
        return "task state is ahead of or behind journal authority"
    if task.status == "activating":
        if task.activation_state is None:
            return "activating task lacks activation state"
        task_state_index = _STATES.index(task.activation_state)
        journal_state_index = _STATES.index(journal.state)
        if task_state_index > journal_state_index:
            return "task activation state is ahead of journal authority"
    if task.status == "completed":
        if journal.state != "journal_completed" or task.activation_state is not None:
            return "completed task is not backed by a completed journal"
    elif task.current_generation != journal.previous_generation:
        return "task current generation changed before completion"
    return None


def plan_recovery(evidence: RecoveryEvidence) -> RecoveryPlan:
    error = _authority_error(evidence)
    if error is not None:
        return _repair(evidence, error)
    journal = evidence.journal
    task = evidence.task
    assert task is not None
    pointer_kind = _pointer_kind(evidence)

    if task.status == "cancel_requested":
        if journal.state_sequence <= 5:
            return RecoveryPlan(
                journal.journal_id,
                journal.candidate_generation,
                "cancel_and_cleanup",
                journal.state_sequence,
                "cancellation remains before the durable pointer cutoff",
            )
        return _repair(evidence, "cancel_requested is impossible at or after pointer_prepared")

    if journal.baseline_generation is None:
        if pointer_kind != "missing":
            return _repair(evidence, "initial generation requires a missing current pointer")
    elif pointer_kind == "missing":
        return _repair(evidence, "current pointer is missing despite a declared baseline")

    if journal.state_sequence <= 5:
        expected_pointer_kind = "missing" if journal.baseline_generation is None else "baseline"
        if pointer_kind != expected_pointer_kind:
            return _repair(evidence, "current pointer changed before pointer preparation")
    if journal.state_sequence >= 8 and pointer_kind != "candidate":
        return _repair(evidence, "verified activation does not match current pointer")

    if journal.state == "created":
        action = "drop_candidate_and_requeue"
    elif journal.state == "building":
        action = "quarantine_candidate_and_fail"
    elif journal.state == "validating":
        action = "restart_full_validation"
    elif journal.state == "sealed":
        if not evidence.candidate_sealed:
            return _repair(evidence, "sealed journal lacks a sealed candidate")
        action = "validate_sealed_and_close_storage"
    elif journal.state == "storage_closed":
        if not evidence.candidate_sealed:
            return _repair(evidence, "storage_closed journal lacks a sealed candidate")
        action = "revalidate_and_prepare_pointer"
    elif journal.state == "pointer_prepared":
        if pointer_kind == "candidate":
            action = "verify_replaced_pointer"
        elif pointer_kind == "baseline" or (journal.baseline_generation is None and pointer_kind == "missing"):
            action = "replace_prepared_pointer" if evidence.pointer_temp_valid else "rewrite_pointer_temp_and_replace"
        else:
            return _repair(evidence, "pointer_prepared observed an unrelated current pointer")
    elif journal.state == "pointer_replaced":
        if pointer_kind == "candidate":
            action = "verify_replaced_pointer"
        elif pointer_kind == "baseline" or (journal.baseline_generation is None and pointer_kind == "missing"):
            action = "redo_pointer_replace"
        else:
            return _repair(evidence, "pointer_replaced observed an unrelated current pointer")
    elif journal.state == "pointer_reread_verified":
        action = "complete_journal_then_task"
    elif task.status == "completed":
        if task.current_generation != journal.candidate_generation:
            return _repair(evidence, "completed task points at another generation")
        action = "no_op"
    else:
        action = "complete_task"

    return RecoveryPlan(
        journal_id=journal.journal_id,
        generation_id=journal.candidate_generation,
        action=action,
        expected_state_sequence=journal.state_sequence,
        reason=f"resume {journal.state} using verified joint authority",
    )


class RecoveryEffectPort(Protocol):
    """Single side-effect boundary for crash recovery execution."""

    def read_evidence(self, journal_id: str) -> RecoveryEvidence: ...

    def drop_candidate_and_requeue(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def quarantine_candidate_and_fail(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def restart_full_validation(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def validate_sealed_and_close_storage(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def revalidate_and_prepare_pointer(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def verify_replaced_pointer(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def replace_prepared_pointer(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def rewrite_pointer_temp_and_replace(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def redo_pointer_replace(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def cancel_and_cleanup(self, evidence: RecoveryEvidence, expected_state_sequence: int) -> None: ...

    def complete_journal(
        self,
        journal_id: str,
        generation_id: str,
        expected_state_sequence: int,
    ) -> None: ...

    def complete_task(
        self,
        task_id: str,
        journal_id: str,
        generation_id: str,
        expected_state_sequence: int,
    ) -> None: ...

    def quarantine(
        self,
        journal_id: str,
        generation_id: str,
        expected_state_sequence: int,
    ) -> None: ...

    def is_quarantined(self, journal_id: str, generation_id: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class RecoveryExecutionResult:
    journal_id: str
    generation_id: str
    action: str
    final_plan: RecoveryPlan
    quarantined_journal_ids: tuple[str, ...]


def _same_plan(left: RecoveryPlan, right: RecoveryPlan) -> bool:
    return (
        left.journal_id,
        left.generation_id,
        left.action,
        left.expected_state_sequence,
        left.repair_required,
    ) == (
        right.journal_id,
        right.generation_id,
        right.action,
        right.expected_state_sequence,
        right.repair_required,
    )


def _fresh_executable_plan(port: RecoveryEffectPort, expected: RecoveryPlan) -> tuple[RecoveryEvidence, RecoveryPlan]:
    evidence = port.read_evidence(expected.journal_id)
    fresh = plan_recovery(evidence)
    if expected.repair_required or fresh.repair_required or not _same_plan(fresh, expected):
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: stale or non-executable recovery plan")
    return evidence, fresh


def execute_recovery(
    plan: RecoveryPlan,
    port: RecoveryEffectPort,
    *,
    losers: tuple[RecoveryPlan, ...] = (),
) -> RecoveryExecutionResult:
    """Execute one recovery action with sequence-CAS effects and postcondition rereads."""

    quarantined: list[str] = []
    for loser in losers:
        loser_evidence, loser_fresh = _fresh_executable_plan(port, loser)
        if (loser_fresh.journal_id, loser_fresh.generation_id) == (plan.journal_id, plan.generation_id):
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: selected recovery candidate cannot be quarantined")
        port.quarantine(
            loser_fresh.journal_id,
            loser_fresh.generation_id,
            loser_fresh.expected_state_sequence,
        )
        if not port.is_quarantined(loser_fresh.journal_id, loser_fresh.generation_id):
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: loser quarantine was not durable")
        quarantined.append(loser_fresh.journal_id)

    evidence, fresh = _fresh_executable_plan(port, plan)
    if fresh.action == "repair_required":
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: repair plan cannot execute")
    if fresh.action == "complete_journal_then_task":
        port.complete_journal(
            fresh.journal_id,
            fresh.generation_id,
            fresh.expected_state_sequence,
        )
        after_journal = port.read_evidence(fresh.journal_id)
        after_journal_plan = plan_recovery(after_journal)
        if after_journal_plan.repair_required or after_journal.journal.state != "journal_completed":
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: journal completion was not durable")
        assert after_journal.task is not None
        port.complete_task(
            after_journal.task.task_id,
            fresh.journal_id,
            fresh.generation_id,
            after_journal.journal.state_sequence,
        )
    elif fresh.action == "complete_task":
        if evidence.journal.state != "journal_completed" or evidence.task is None:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: task completion lacks journal authority")
        port.complete_task(
            evidence.task.task_id,
            fresh.journal_id,
            fresh.generation_id,
            fresh.expected_state_sequence,
        )
    elif fresh.action == "no_op":
        pass
    elif fresh.action == "drop_candidate_and_requeue":
        port.drop_candidate_and_requeue(evidence, fresh.expected_state_sequence)
    elif fresh.action == "quarantine_candidate_and_fail":
        port.quarantine_candidate_and_fail(evidence, fresh.expected_state_sequence)
    elif fresh.action == "restart_full_validation":
        port.restart_full_validation(evidence, fresh.expected_state_sequence)
    elif fresh.action == "validate_sealed_and_close_storage":
        port.validate_sealed_and_close_storage(evidence, fresh.expected_state_sequence)
    elif fresh.action == "revalidate_and_prepare_pointer":
        port.revalidate_and_prepare_pointer(evidence, fresh.expected_state_sequence)
    elif fresh.action == "verify_replaced_pointer":
        port.verify_replaced_pointer(evidence, fresh.expected_state_sequence)
    elif fresh.action == "replace_prepared_pointer":
        port.replace_prepared_pointer(evidence, fresh.expected_state_sequence)
    elif fresh.action == "rewrite_pointer_temp_and_replace":
        port.rewrite_pointer_temp_and_replace(evidence, fresh.expected_state_sequence)
    elif fresh.action == "redo_pointer_replace":
        port.redo_pointer_replace(evidence, fresh.expected_state_sequence)
    elif fresh.action == "cancel_and_cleanup":
        port.cancel_and_cleanup(evidence, fresh.expected_state_sequence)
    else:
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: unknown recovery action")

    final_evidence = port.read_evidence(fresh.journal_id)
    final_plan = plan_recovery(final_evidence)
    if final_plan.repair_required:
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: recovery postcondition failed")
    if fresh.action in {"complete_journal_then_task", "complete_task"}:
        final_task = final_evidence.task
        if (
            final_evidence.journal.state != "journal_completed"
            or final_task is None
            or final_task.status != "completed"
            or final_task.activation_state is not None
            or final_task.current_generation != fresh.generation_id
            or final_plan.action != "no_op"
        ):
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: task completion was not durable")
    if fresh.action != "no_op" and _same_plan(final_plan, fresh):
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED: recovery action made no durable progress")
    return RecoveryExecutionResult(
        journal_id=fresh.journal_id,
        generation_id=fresh.generation_id,
        action=fresh.action,
        final_plan=final_plan,
        quarantined_journal_ids=tuple(quarantined),
    )


def select_recovery_target(candidates: tuple[RecoveryEvidence, ...]) -> RecoverySelection:
    grouped: dict[tuple[str, str], RecoveryEvidence] = {}
    for candidate in candidates:
        key = (candidate.journal.journal_id, candidate.journal.candidate_generation)
        prior = grouped.get(key)
        if prior is not None and prior != candidate:
            return RecoverySelection(
                selected=None,
                quarantine_identities=tuple(
                    sorted(
                        {(item.journal.journal_id, item.journal.candidate_generation) for item in candidates},
                        key=lambda identity: (identity[0].encode(), identity[1].encode()),
                    )
                ),
                repair_required=True,
                reason="duplicate recovery identity has contradictory evidence",
            )
        grouped[key] = candidate

    unique_candidates = tuple(grouped.values())
    evaluated = tuple((candidate, plan_recovery(candidate)) for candidate in unique_candidates)
    valid = tuple((candidate, plan) for candidate, plan in evaluated if not plan.repair_required)
    if not valid:
        return RecoverySelection(
            selected=None,
            quarantine_identities=tuple(
                sorted(
                    {(item.journal.journal_id, item.journal.candidate_generation) for item in unique_candidates},
                    key=lambda identity: (identity[0].encode(), identity[1].encode()),
                )
            ),
            repair_required=True,
            reason="no candidate has valid joint recovery authority",
        )
    highest = max(item.journal.state_sequence for item, _ in valid)
    winners = tuple(item for item, _ in valid if item.journal.state_sequence == highest)
    if len(winners) != 1:
        return RecoverySelection(
            selected=None,
            quarantine_identities=tuple(
                sorted(
                    {(item.journal.journal_id, item.journal.candidate_generation) for item in unique_candidates},
                    key=lambda identity: (identity[0].encode(), identity[1].encode()),
                )
            ),
            repair_required=True,
            reason="multiple candidates share the highest valid recovery sequence",
        )
    selected = winners[0]
    selected_key = (selected.journal.journal_id, selected.journal.candidate_generation)
    quarantine = tuple(
        sorted(
            {
                (item.journal.journal_id, item.journal.candidate_generation)
                for item in unique_candidates
                if (item.journal.journal_id, item.journal.candidate_generation) != selected_key
            },
            key=lambda identity: (identity[0].encode(), identity[1].encode()),
        )
    )
    return RecoverySelection(
        selected=selected,
        quarantine_identities=quarantine,
        repair_required=False,
        reason="selected the unique highest valid journal sequence",
    )
