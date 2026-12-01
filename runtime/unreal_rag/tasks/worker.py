from __future__ import annotations

from dataclasses import dataclass

from unreal_rag.tasks.model import IndexTask

_ACCEPTING = frozenset({"running", "validating"})


@dataclass(frozen=True, slots=True)
class WorkerAssignment:
    owner_epoch: int
    task_id: str
    candidate_generation: str

    @classmethod
    def from_task(cls, task: IndexTask) -> WorkerAssignment:
        if task.owner_epoch is None or task.candidate_generation is None:
            raise ValueError("task lacks worker fencing authority")
        return cls(task.owner_epoch, task.task_id, task.candidate_generation)


@dataclass(frozen=True, slots=True)
class WorkerResult:
    owner_epoch: int
    task_id: str
    candidate_generation: str
    result_id: str


@dataclass(frozen=True, slots=True)
class WorkerDiagnostic:
    code: str
    result_id: str


class WorkerResultGate:
    def __init__(self) -> None:
        self._diagnostics: list[WorkerDiagnostic] = []

    @property
    def diagnostics(self) -> tuple[WorkerDiagnostic, ...]:
        return tuple(self._diagnostics)

    def discard(self, result: WorkerResult) -> None:
        self._diagnostics.append(WorkerDiagnostic("WORKER_RESULT_FENCED", result.result_id))

    def accept(self, result: WorkerResult, *, current_task: IndexTask) -> bool:
        matches = (
            current_task.status in _ACCEPTING
            and current_task.owner_epoch == result.owner_epoch
            and current_task.task_id == result.task_id
            and current_task.candidate_generation == result.candidate_generation
        )
        if matches:
            return True
        self.discard(result)
        return False
