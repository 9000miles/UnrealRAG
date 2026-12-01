from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from unreal_rag.index.activation import ActivationCoordinator, CurrentPointer, CurrentPointerStore
from unreal_rag.index.journal import JournalRecord, JournalStore
from unreal_rag.owner.service import OwnerService
from unreal_rag.tasks.model import IndexTask, IndexTaskRequest
from unreal_rag.tasks.service import CancelTooLateError, OwnerDecisionLock, OwnerTaskControl, TaskService
from unreal_rag.tasks.store import TaskStore

from index.test_journal_transitions import record


def task(*, status: str = "queued", activation_state: str | None = None) -> IndexTask:
    request = IndexTaskRequest(
        task_type="index_build",
        project_identity="project-1",
        preview_receipt_id="receipt-1",
        scope="text",
        baseline_generation="gen-1",
        text_participation="rebuild",
        text_source_generation=None,
        asset_participation="carry_forward",
        asset_source_generation="gen-1",
    )
    phase = (
        "cancelling"
        if status == "cancel_requested"
        else "indexing_text"
        if status == "running"
        else status
    )
    return IndexTask(
        task_id="task-1",
        request_sha256=request.request_sha256,
        task_type="index_build",
        project_identity="project-1",
        preview_receipt_id="receipt-1",
        scope="text",
        baseline_generation="gen-1",
        text_participation="rebuild",
        text_source_generation=None,
        asset_participation="carry_forward",
        asset_source_generation="gen-1",
        created_at="2026-01-01T00:00:00Z",
        status=status,
        phase=phase,
        owner_epoch=7,
        candidate_generation="gen-2",
        activation_state=activation_state,
        started_at=(
            "2026-01-01T00:00:30Z"
            if status in {"running", "validating", "activating", "completed", "cancelled", "failed"}
            else None
        ),
        error_code="TEST_FAILED" if status == "failed" else None,
        finished_at="2026-01-01T00:01:00Z" if status in {"completed", "cancelled", "failed"} else None,
    )


def stores(tmp_path: Path, initial: IndexTask) -> tuple[TaskStore, JournalStore, TaskService, OwnerTaskControl]:
    project_root = tmp_path / "project"
    project_root.mkdir(parents=True)
    control = OwnerService(project_root).acquire_task_control()
    initial = replace(initial, owner_epoch=control.decisions.owner_epoch)
    tasks = TaskStore(tmp_path / "tasks")
    tasks.create(initial)
    journals = JournalStore(tmp_path / "journals")
    return tasks, journals, control.service(tasks, journals), control


def advance(journals: JournalStore, target: str, *, owner_epoch: int = 7) -> JournalRecord:
    current = journals.create(replace(record(), owner_epoch=owner_epoch))
    states = ("building", "validating", "sealed", "storage_closed", "pointer_prepared")
    for index, state in enumerate(states, start=1):
        if current.state == target:
            break
        current = journals.transition(
            current.journal_id,
            current.state,
            state,
            updated_at=f"2026-01-01T00:00:0{index}Z",
            pointer_temp_sha256="e" * 64 if state == "pointer_prepared" else None,
        )
    return current


@pytest.mark.parametrize("status", ["queued", "running", "validating"])
def test_cancel_before_activation_cutoff_is_durable_across_reopen(tmp_path: Path, status: str) -> None:
    tasks, journals, service, control = stores(tmp_path, task(status=status))
    cancelled = service.cancel("task-1")
    assert cancelled.status == "cancel_requested"
    assert control.service(TaskStore(tmp_path / "tasks"), journals).get("task-1") == cancelled
    assert service.cancel("task-1") == cancelled


def test_cancel_before_pointer_prepared_blocks_real_activation(tmp_path: Path) -> None:
    tasks, journals, service, control = stores(tmp_path, task(status="activating", activation_state="storage_closed"))
    persisted = advance(journals, "storage_closed", owner_epoch=control.decisions.owner_epoch)
    assert persisted.state == "storage_closed"
    assert service.cancel("task-1", journal_id="journal-1").status == "cancel_requested"

    pointers = CurrentPointerStore(tmp_path / "control")
    previous = CurrentPointer(1, "gen-1", "a" * 64, 6, "journal-0", "best_effort")
    pointers.seed_for_test(previous)
    coordinator = control.activation_coordinator(
        journals=journals,
        pointers=pointers,
        candidate_validator=lambda _journal, _candidate, _previous: 7,
    )
    assert (
        service.activate(
            coordinator=coordinator,
            journal_id="journal-1",
            expected_previous=previous,
            candidate=CurrentPointer(
                1,
                "gen-2",
                "b" * 64,
                control.decisions.owner_epoch,
                "journal-1",
                "best_effort",
            ),
            timestamp_provider=lambda: "2026-01-01T00:00:06Z",
            finished_at="2026-01-01T00:01:00Z",
        )
        is None
    )
    assert journals.read("journal-1").state == "storage_closed"
    assert pointers.read() == previous


def test_real_activation_completes_journal_before_durable_task(tmp_path: Path) -> None:
    tasks, journals, service, control = stores(tmp_path, task(status="activating", activation_state="storage_closed"))
    advance(journals, "storage_closed", owner_epoch=control.decisions.owner_epoch)
    pointers = CurrentPointerStore(tmp_path / "control")
    previous = CurrentPointer(1, "gen-1", "a" * 64, 6, "journal-0", "best_effort")
    candidate = CurrentPointer(
        1,
        "gen-2",
        "b" * 64,
        control.decisions.owner_epoch,
        "journal-1",
        "best_effort",
    )
    pointers.seed_for_test(previous)
    coordinator = control.activation_coordinator(
        journals=journals,
        pointers=pointers,
        candidate_validator=lambda _journal, _candidate, _previous: control.decisions.owner_epoch,
    )
    observations: list[tuple[str, str]] = []
    task_fault_points: list[str] = []

    def task_fault(point: str) -> None:
        task_fault_points.append(point)

    service = control.service(
        TaskStore(tmp_path / "tasks", fault_injector=task_fault),
        journals,
    )

    def timestamp() -> str:
        observations.append((journals.read("journal-1").state, tasks.read("task-1").status))
        return "2026-01-01T00:00:06Z"

    completed_journal = service.activate(
        coordinator=coordinator,
        journal_id="journal-1",
        expected_previous=previous,
        candidate=candidate,
        timestamp_provider=timestamp,
        finished_at="2026-01-01T00:01:00Z",
    )
    assert completed_journal is not None and completed_journal.state == "journal_completed"
    reopened = TaskStore(tmp_path / "tasks").read("task-1")
    assert reopened.status == "completed" and reopened.activation_state is None
    assert observations[-1][1] == "activating"
    assert task_fault_points.count("task_after_reread") == 5
    assert journals.read("journal-1").state == "journal_completed"


def test_pointer_cutoff_and_cancel_share_owner_serialization(tmp_path: Path) -> None:
    tasks, journals, service, control = stores(tmp_path, task(status="activating", activation_state="storage_closed"))
    advance(journals, "pointer_prepared", owner_epoch=control.decisions.owner_epoch)
    entered = threading.Event()
    release = threading.Event()

    def hold_owner() -> None:
        with service.decision_lock:
            entered.set()
            assert release.wait(timeout=2)

    with ThreadPoolExecutor(max_workers=2) as executor:
        holder = executor.submit(hold_owner)
        assert entered.wait(timeout=2)
        cancellation = executor.submit(service.cancel, "task-1", journal_id="journal-1")
        assert not cancellation.done()
        release.set()
        holder.result(timeout=2)
        with pytest.raises(CancelTooLateError) as caught:
            cancellation.result(timeout=2)
    assert caught.value.task == tasks.read("task-1")


def test_owner_task_control_does_not_expose_raw_owner_lease(tmp_path: Path) -> None:
    project_root = tmp_path / "project-private"
    project_root.mkdir()
    control = OwnerService(project_root).acquire_task_control()
    try:
        assert not hasattr(control, "owner_lease")
    finally:
        control.release()


def test_runtime_rejects_every_schema_incoherent_public_state() -> None:
    invalid_mappings = (
        {**task().to_persistent_mapping(), "phase": "running"},
        {**task(status="running").to_persistent_mapping(), "phase": "queued"},
        {**task(status="running").to_persistent_mapping(), "started_at": None},
        {**task(status="validating").to_persistent_mapping(), "phase": "indexing_text"},
        {
            **task(status="activating", activation_state="storage_closed").to_persistent_mapping(),
            "finished_at": "2026-01-01T00:01:00Z",
        },
        {**task(status="completed").to_persistent_mapping(), "started_at": None},
        {**task(status="cancelled").to_persistent_mapping(), "phase": "queued"},
        {**task(status="failed").to_persistent_mapping(), "error_code": None},
        {
            **task(status="activating", activation_state="storage_closed").to_persistent_mapping(),
            "activation_state": "bogus",
        },
        {
            **task(status="activating", activation_state="storage_closed").to_persistent_mapping(),
            "started_at": "",
        },
        {**task().to_persistent_mapping(), "task_type": "bogus"},
        {**task().to_persistent_mapping(), "scope": "bogus"},
        {**task().to_persistent_mapping(), "text_participation": "bogus"},
        {**task().to_persistent_mapping(), "progress_total": True},
        {**task().to_persistent_mapping(), "progress_completed": False},
    )
    for mapping in invalid_mappings:
        with pytest.raises(ValueError):
            IndexTask(**mapping)


def test_owner_service_is_the_only_task_control_composition_root(tmp_path: Path) -> None:
    project_root = tmp_path / "project"
    project_root.mkdir()
    owner = OwnerService(project_root)
    control = owner.acquire_task_control()
    try:
        first = control.service(TaskStore(tmp_path / "tasks-a"))
        second = control.service(TaskStore(tmp_path / "tasks-b"))
        assert first.decision_lock is second.decision_lock
        assert not hasattr(control, "owner_lease")
        with pytest.raises(TypeError):
            OwnerDecisionLock(object())
        with pytest.raises(TypeError):
            TaskService(
                TaskStore(tmp_path / "tasks-c"),
                _control=control,
                _token=object(),
            )
        with pytest.raises(TypeError, match="OwnerTaskControl"):
            ActivationCoordinator(
                journals=JournalStore(tmp_path / "journals-bypass"),
                pointers=CurrentPointerStore(tmp_path / "control-bypass"),
                owner_lease=object(),
                candidate_validator=lambda _journal, _candidate, _previous: 1,
            )
    finally:
        control.release()


def test_activation_coordinator_cannot_cross_owner_decision_domains(tmp_path: Path) -> None:
    project_a = tmp_path / "project-a"
    project_b = tmp_path / "project-b"
    project_a.mkdir()
    project_b.mkdir()
    control_a = OwnerService(project_a).acquire_task_control()
    control_b = OwnerService(project_b).acquire_task_control()
    try:
        tasks = TaskStore(tmp_path / "tasks-cross-owner")
        tasks.create(replace(task(status="activating", activation_state="storage_closed"), owner_epoch=1))
        journals = JournalStore(tmp_path / "journals-cross-owner")
        advance(journals, "storage_closed", owner_epoch=1)
        coordinator = control_a.activation_coordinator(
            journals=journals,
            pointers=CurrentPointerStore(tmp_path / "control-cross-owner"),
            candidate_validator=lambda _journal, _candidate, _previous: 1,
        )
        with pytest.raises(TypeError, match="OwnerTaskControl"):
            control_b.service(tasks, journals).activate(
                coordinator=coordinator,
                journal_id="journal-1",
                expected_previous=None,
                candidate=CurrentPointer(1, "gen-2", "b" * 64, 1, "journal-1", "best_effort"),
                timestamp_provider=lambda: "2026-01-01T00:00:06Z",
                finished_at="2026-01-01T00:01:00Z",
            )
    finally:
        control_a.release()
        control_b.release()


def test_task_service_rejects_duck_typed_activation_coordinator_before_side_effects(tmp_path: Path) -> None:
    tasks, journals, service, control = stores(
        tmp_path,
        task(status="activating", activation_state="storage_closed"),
    )
    advance(journals, "storage_closed", owner_epoch=control.decisions.owner_epoch)
    effects: list[str] = []

    class FakeCoordinator:
        def is_bound_to(self, _decision_lock: object) -> bool:
            return True

        def activate(self, **_kwargs: object) -> JournalRecord:
            effects.append("activated")
            raise AssertionError("fake coordinator reached activation")

    try:
        with pytest.raises(TypeError, match="OwnerTaskControl"):
            service.activate(
                coordinator=FakeCoordinator(),  # type: ignore[arg-type]
                journal_id="journal-1",
                expected_previous=None,
                candidate=CurrentPointer(
                    1,
                    "gen-2",
                    "b" * 64,
                    control.decisions.owner_epoch,
                    "journal-1",
                    "best_effort",
                ),
                timestamp_provider=lambda: "2026-01-01T00:00:06Z",
                finished_at="2026-01-01T00:01:00Z",
            )
        assert effects == []
        assert journals.read("journal-1").state == "storage_closed"
        assert tasks.read("task-1").status == "activating"
    finally:
        control.release()


def test_two_services_share_real_owner_decision_lock(tmp_path: Path) -> None:
    tasks = TaskStore(tmp_path / "tasks")
    tasks.create(task(status="activating", activation_state="storage_closed"))
    journals = JournalStore(tmp_path / "journals")
    advance(journals, "pointer_prepared")
    project_root = tmp_path / "project"
    project_root.mkdir()
    control = OwnerService(project_root).acquire_task_control()
    first = control.service(tasks, journals)
    second = control.service(TaskStore(tmp_path / "tasks"), journals)
    entered = threading.Event()
    release = threading.Event()

    def hold_owner() -> None:
        with first.decision_lock:
            entered.set()
            assert release.wait(timeout=2)

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            holder = executor.submit(hold_owner)
            assert entered.wait(timeout=2)
            cancellation = executor.submit(second.cancel, "task-1", journal_id="journal-1")
            assert not cancellation.done()
            release.set()
            holder.result(timeout=2)
            with pytest.raises(CancelTooLateError):
                cancellation.result(timeout=2)
    finally:
        control.release()


def test_released_owner_lease_rejects_task_mutation(tmp_path: Path) -> None:
    tasks = TaskStore(tmp_path / "tasks")
    tasks.create(task(status="running"))
    project_root = tmp_path / "project"
    project_root.mkdir()
    control = OwnerService(project_root).acquire_task_control()
    service = control.service(tasks)
    control.release()
    with pytest.raises(ValueError, match="PROJECT_OWNER_BUSY"):
        service.cancel("task-1")
    assert tasks.read("task-1").status == "running"


@pytest.mark.parametrize("state", ["pointer_prepared", "pointer_replaced", "pointer_reread_verified", "journal_completed"])
def test_cancel_after_durable_cutoff_is_stably_rejected(tmp_path: Path, state: str) -> None:
    tasks, journals, service, control = stores(tmp_path, task(status="activating", activation_state="storage_closed"))
    current = advance(journals, "pointer_prepared", owner_epoch=control.decisions.owner_epoch)
    for next_state in ("pointer_replaced", "pointer_reread_verified", "journal_completed"):
        if current.state == state:
            break
        current = journals.transition(current.journal_id, current.state, next_state, updated_at="2026-01-01T00:00:08Z")
    with pytest.raises(CancelTooLateError) as caught:
        service.cancel("task-1", journal_id="journal-1")
    assert caught.value.task == tasks.read("task-1")
    assert caught.value.details == {"task": caught.value.task.to_mapping()}


@pytest.mark.parametrize("fault_point", ["task_after_flush", "task_after_replace", "task_after_reread"])
def test_task_store_fault_windows_reopen_to_old_or_verified_new(tmp_path: Path, fault_point: str) -> None:
    root = tmp_path / "tasks"
    initial = task(status="running")
    TaskStore(root).create(initial)

    def fault(point: str) -> None:
        if point == fault_point:
            raise OSError(point)

    store = TaskStore(root, fault_injector=fault)
    candidate = replace(initial, status="validating", phase="validating")
    with pytest.raises(OSError):
        store.replace(initial, candidate)
    assert TaskStore(root).read("task-1") in {initial, candidate}


def test_finish_cancellation_runs_cleanup_before_durable_terminal_state(tmp_path: Path) -> None:
    tasks, journals, service, control = stores(tmp_path, task(status="running"))
    requested = service.cancel("task-1")
    observed: list[str] = []

    def cleanup(current: IndexTask) -> None:
        observed.append(current.status)
        assert tasks.read(current.task_id).status == "cancel_requested"

    cancelled = service.finish_cancellation(
        requested.task_id,
        finished_at="2026-01-01T00:01:00Z",
        cleanup=cleanup,
    )
    assert observed == ["cancel_requested"]
    assert cancelled.status == "cancelled" and cancelled.cancel_requested is False
    assert control.service(TaskStore(tmp_path / "tasks"), journals).get("task-1") == cancelled
    assert service.finish_cancellation(
        requested.task_id,
        finished_at="ignored",
        cleanup=lambda _task: pytest.fail("terminal cancellation repeated cleanup"),
    ) == cancelled


def test_cancellation_cleanup_failure_keeps_cancel_requested(tmp_path: Path) -> None:
    tasks, _journals, service, _control = stores(tmp_path, task(status="validating"))
    service.cancel("task-1")
    with pytest.raises(OSError, match="cleanup"):
        service.finish_cancellation(
            "task-1",
            finished_at="2026-01-01T00:01:00Z",
            cleanup=lambda _task: (_ for _ in ()).throw(OSError("cleanup")),
        )
    assert tasks.read("task-1").status == "cancel_requested"


def test_machine_schema_rejects_incoherent_task_state() -> None:
    schema = json.loads((Path(__file__).parents[2] / "contracts" / "index-task.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    invalid = task(status="completed").to_mapping()
    invalid.update({"phase": "queued", "finished_at": None, "cancel_requested": True})
    assert list(validator.iter_errors(invalid))


def test_all_public_task_states_round_trip_machine_schema() -> None:
    schema = json.loads((Path(__file__).parents[2] / "contracts" / "index-task.schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    samples = (
        task(),
        task(status="running"),
        task(status="validating"),
        task(status="activating", activation_state="storage_closed"),
        task(status="cancel_requested"),
        task(status="completed"),
        task(status="cancelled"),
        task(status="failed"),
    )
    for sample in samples:
        assert list(validator.iter_errors(sample.to_mapping())) == []
