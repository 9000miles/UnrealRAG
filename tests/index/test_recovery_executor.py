from __future__ import annotations

from dataclasses import replace

import pytest
from unreal_rag.index.recover import RecoveryEvidence, RecoveryPlan, execute_recovery, plan_recovery

from index.test_recovery_matrix import evidence


class FakeRecoveryPort:
    def __init__(self, items: dict[str, RecoveryEvidence]) -> None:
        self.items = items
        self.calls: list[tuple[str, int]] = []
        self.quarantined: set[tuple[str, str]] = set()
        self.no_progress = False
        self.skip_task_completion = False

    def read_evidence(self, journal_id: str) -> RecoveryEvidence:
        return self.items[journal_id]

    def _advance(self, item: RecoveryEvidence, expected: int, state: str) -> None:
        assert item.journal.state_sequence == expected
        self.calls.append((state, expected))
        if not self.no_progress:
            self.items[item.journal.journal_id] = replace(
                item,
                journal=replace(item.journal, state=state, state_sequence=expected + 1),
            )

    def drop_candidate_and_requeue(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "building")

    def quarantine_candidate_and_fail(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "building")

    def restart_full_validation(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "validating")

    def validate_sealed_and_close_storage(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "storage_closed")

    def revalidate_and_prepare_pointer(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "pointer_prepared")

    def verify_replaced_pointer(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "pointer_reread_verified")

    def replace_prepared_pointer(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "pointer_replaced")

    def rewrite_pointer_temp_and_replace(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "pointer_replaced")

    def redo_pointer_replace(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "pointer_replaced")

    def cancel_and_cleanup(self, item: RecoveryEvidence, expected: int) -> None:
        self._advance(item, expected, "building")

    def complete_journal(self, journal_id: str, generation_id: str, expected: int) -> None:
        item = self.items[journal_id]
        assert generation_id == item.journal.candidate_generation
        self.calls.append(("complete_journal", expected))
        self.items[journal_id] = replace(
            item,
            journal=replace(item.journal, state="journal_completed", state_sequence=expected + 1),
            task=replace(item.task, activation_state="journal_completed") if item.task is not None else None,
        )

    def complete_task(self, task_id: str, journal_id: str, generation_id: str, expected: int) -> None:
        item = self.items[journal_id]
        assert item.task is not None and item.task.task_id == task_id
        assert item.journal.state == "journal_completed"
        self.calls.append(("complete_task", expected))
        if self.skip_task_completion:
            return
        self.items[journal_id] = replace(
            item,
            task=replace(
                item.task,
                status="completed",
                activation_state="journal_completed",
                current_generation=generation_id,
            ),
        )

    def quarantine(self, journal_id: str, generation_id: str, expected: int) -> None:
        item = self.items[journal_id]
        assert item.journal.state_sequence == expected
        self.calls.append(("quarantine", expected))
        self.quarantined.add((journal_id, generation_id))

    def is_quarantined(self, journal_id: str, generation_id: str) -> bool:
        return (journal_id, generation_id) in self.quarantined


def _with_identity(item: RecoveryEvidence, journal_id: str, generation_id: str) -> RecoveryEvidence:
    assert item.task is not None
    assert item.manifest is not None
    updated_manifest = replace(item.manifest, generation_id=generation_id)
    updated_journal = replace(
        item.journal,
        journal_id=journal_id,
        candidate_generation=generation_id,
        manifest_sha256=updated_manifest.manifest_sha256,
    )
    updated_current = item.current
    if updated_current is not None and updated_current.generation_id == item.journal.candidate_generation:
        updated_current = replace(
            updated_current,
            generation_id=generation_id,
            manifest_sha256=updated_manifest.manifest_sha256,
            journal_id=journal_id,
        )
    return replace(
        item,
        journal=updated_journal,
        manifest=updated_manifest,
        current=updated_current,
        task=replace(item.task, candidate_generation=generation_id),
    )


def test_executor_rejects_stale_plan_before_effect() -> None:
    original = evidence("sealed")
    fresh = evidence("storage_closed")
    port = FakeRecoveryPort({original.journal.journal_id: fresh})
    with pytest.raises(ValueError, match="stale or non-executable"):
        execute_recovery(plan_recovery(original), port)
    assert port.calls == []


def test_executor_rejects_repair_and_no_durable_progress() -> None:
    broken = evidence("sealed", current="missing")
    port = FakeRecoveryPort({broken.journal.journal_id: broken})
    with pytest.raises(ValueError, match="stale or non-executable"):
        execute_recovery(plan_recovery(broken), port)

    valid = evidence("sealed")
    port = FakeRecoveryPort({valid.journal.journal_id: valid})
    port.no_progress = True
    with pytest.raises(ValueError, match="no durable progress"):
        execute_recovery(plan_recovery(valid), port)


def test_executor_completes_journal_before_task_and_rereads() -> None:
    item = evidence("pointer_reread_verified", current="candidate")
    port = FakeRecoveryPort({item.journal.journal_id: item})
    result = execute_recovery(plan_recovery(item), port)
    assert [name for name, _ in port.calls] == ["complete_journal", "complete_task"]
    assert result.final_plan.action == "no_op"


def test_executor_rejects_non_durable_task_completion() -> None:
    item = evidence("pointer_reread_verified", current="candidate")
    port = FakeRecoveryPort({item.journal.journal_id: item})
    port.skip_task_completion = True
    with pytest.raises(ValueError, match="task completion was not durable"):
        execute_recovery(plan_recovery(item), port)

    completed_journal = port.items[item.journal.journal_id]
    assert plan_recovery(completed_journal).action == "complete_task"
    with pytest.raises(ValueError, match="task completion was not durable"):
        execute_recovery(plan_recovery(completed_journal), port)


def test_executor_quarantines_loser_before_selected_action() -> None:
    winner = _with_identity(evidence("pointer_reread_verified", current="candidate"), "winner", "gen-winner")
    loser = _with_identity(evidence("sealed"), "loser", "gen-loser")
    port = FakeRecoveryPort({"winner": winner, "loser": loser})
    execute_recovery(plan_recovery(winner), port, losers=(plan_recovery(loser),))
    assert port.calls[0][0] == "quarantine"
    assert ("loser", "gen-loser") in port.quarantined


def test_executor_rejects_selected_candidate_in_losers() -> None:
    item = evidence("sealed")
    plan: RecoveryPlan = plan_recovery(item)
    port = FakeRecoveryPort({item.journal.journal_id: item})
    with pytest.raises(ValueError, match="cannot be quarantined"):
        execute_recovery(plan, port, losers=(plan,))
