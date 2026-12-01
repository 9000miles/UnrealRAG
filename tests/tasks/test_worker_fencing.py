from __future__ import annotations

from pathlib import Path

from unreal_rag.owner.service import OwnerService
from unreal_rag.tasks.model import IndexTask, IndexTaskRequest
from unreal_rag.tasks.service import OwnerTaskControl, TaskService
from unreal_rag.tasks.store import TaskStore
from unreal_rag.tasks.worker import WorkerAssignment, WorkerResult, WorkerResultGate


def make_service(tasks: TaskStore, project_root: Path) -> tuple[TaskService, OwnerTaskControl]:
    project_root.mkdir(parents=True, exist_ok=True)
    control = OwnerService(project_root).acquire_task_control()
    return control.service(tasks), control


def task(*, status: str = "running") -> IndexTask:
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
        phase="cancelling" if status == "cancel_requested" else "indexing_text" if status == "running" else status,
        owner_epoch=7,
        candidate_generation="gen-2",
        started_at=(
            "2026-01-01T00:00:30Z"
            if status in {"running", "validating", "activating", "completed", "failed"}
            else None
        ),
        error_code="TEST_FAILED" if status == "failed" else None,
        finished_at="2026-01-01T00:01:00Z" if status in {"completed", "cancelled", "failed"} else None,
    )


def result(*, owner_epoch: int = 7, task_id: str = "task-1", candidate_generation: str = "gen-2") -> WorkerResult:
    return WorkerResult(
        owner_epoch=owner_epoch,
        task_id=task_id,
        candidate_generation=candidate_generation,
        result_id="result-1",
    )


def test_assignment_contains_complete_fencing_identity() -> None:
    assignment = WorkerAssignment.from_task(task())
    assert assignment == WorkerAssignment(7, "task-1", "gen-2")


def test_matching_worker_result_is_accepted_through_persistent_owner_service(tmp_path: Path) -> None:
    tasks = TaskStore(tmp_path / "tasks")
    tasks.create(task())
    service, control = make_service(tasks, tmp_path / "project")
    try:
        assert service.accept_worker_result(result()) is True
        assert service.worker_diagnostics == ()
    finally:
        control.release()

    reopened, reopened_control = make_service(TaskStore(tmp_path / "tasks"), tmp_path / "project")
    try:
        assert reopened.accept_worker_result(result()) is True
    finally:
        reopened_control.release()


def test_matching_worker_result_is_accepted() -> None:
    gate = WorkerResultGate()
    assert gate.accept(result(), current_task=task()) is True
    assert gate.diagnostics == ()


def test_each_worker_fence_mismatch_is_discarded_with_safe_diagnostic() -> None:
    gate = WorkerResultGate()
    for stale in (
        result(owner_epoch=6),
        result(task_id="task-old"),
        result(candidate_generation="gen-old"),
    ):
        assert gate.accept(stale, current_task=task()) is False

    assert [diagnostic.code for diagnostic in gate.diagnostics] == [
        "WORKER_RESULT_FENCED",
        "WORKER_RESULT_FENCED",
        "WORKER_RESULT_FENCED",
    ]
    assert all(diagnostic.result_id == "result-1" for diagnostic in gate.diagnostics)
    assert all(not hasattr(diagnostic, "payload") for diagnostic in gate.diagnostics)


def test_result_for_cancelled_or_terminal_task_is_discarded() -> None:
    gate = WorkerResultGate()
    for status in ("cancel_requested", "cancelled", "failed", "completed"):
        assert gate.accept(result(), current_task=task(status=status)) is False
    assert len(gate.diagnostics) == 4


def test_stale_result_is_discarded_against_latest_persistent_task(tmp_path: Path) -> None:
    tasks = TaskStore(tmp_path / "tasks")
    running = tasks.create(task())
    service, control = make_service(tasks, tmp_path / "project")
    tasks.replace(running, task(status="cancel_requested"))
    try:
        assert service.accept_worker_result(result()) is False
        assert len(service.worker_diagnostics) == 1
    finally:
        control.release()


def test_unknown_worker_result_is_safely_discarded(tmp_path: Path) -> None:
    service, control = make_service(TaskStore(tmp_path / "tasks"), tmp_path / "project")
    try:
        assert service.accept_worker_result(result(task_id="task-old")) is False
        assert service.worker_diagnostics[-1].code == "WORKER_RESULT_FENCED"
        assert service.worker_diagnostics[-1].result_id == "result-1"
    finally:
        control.release()


def test_worker_result_cannot_write_storage_directly() -> None:
    assert set(WorkerResult.__dataclass_fields__) == {
        "owner_epoch",
        "task_id",
        "candidate_generation",
        "result_id",
    }
