from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Self

from unreal_rag.index.activation import ActivationCoordinator, CurrentPointer, CurrentPointerStore
from unreal_rag.index.journal import JournalRecord, JournalStore
from unreal_rag.owner.service import OwnerLease
from unreal_rag.tasks.model import IndexTask
from unreal_rag.tasks.store import TaskStore
from unreal_rag.tasks.worker import WorkerDiagnostic, WorkerResult, WorkerResultGate

if TYPE_CHECKING:
    from unreal_rag.backup.service import BackupLimits, BackupService
    from unreal_rag.index.gc import GenerationGarbageCollector
    from unreal_rag.index.leases import ReaderLeaseRegistry

_TERMINAL = frozenset({"completed", "cancelled", "failed"})
_CUTOFF_STATES = frozenset({"pointer_prepared", "pointer_replaced", "pointer_reread_verified", "journal_completed"})


class CancelTooLateError(ValueError):
    error_code = "TASK_CANCEL_TOO_LATE"

    def __init__(self, task: IndexTask) -> None:
        super().__init__(self.error_code)
        self.task = task
        self.details = {"task": task.to_mapping()}


class _OwnerLease(Protocol):
    owner_epoch: int

    def validate_active(self) -> None: ...


_CONTROL_TOKEN = object()


class OwnerDecisionLock:
    """Shared Owner decision lock; every mutation also proves the lease is live."""

    def __init__(self, owner_lease: _OwnerLease, *, _token: object | None = None) -> None:
        if not isinstance(owner_lease, OwnerLease):
            raise TypeError("OwnerDecisionLock requires a real OwnerLease")
        if _token is not _CONTROL_TOKEN:
            if owner_lease._task_control_claimed:
                raise ValueError("task control already claimed")
            raise TypeError("OwnerDecisionLock must be created by OwnerService.acquire_task_control")
        if owner_lease._task_control_claimed:
            raise ValueError("task control already claimed")
        owner_lease._task_control_claimed = True
        self._owner_lease = owner_lease
        self._lock = threading.RLock()

    @property
    def owner_epoch(self) -> int:
        return self._owner_lease.owner_epoch

    def __enter__(self) -> Self:
        self._lock.acquire()
        try:
            self._owner_lease.validate_active()
        except Exception:
            self._lock.release()
            raise
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        try:
            self._owner_lease.validate_active()
        finally:
            self._lock.release()


class OwnerTaskControl:
    """Production composition root sharing one Owner decision lock across task services."""

    _owner_lease: OwnerLease
    _activation_capability: object
    decisions: OwnerDecisionLock

    def __init__(self, owner_lease: _OwnerLease) -> None:
        raise TypeError("OwnerTaskControl must be created by OwnerService.acquire_task_control")

    @classmethod
    def _from_owner_lease(cls, owner_lease: OwnerLease) -> OwnerTaskControl:
        control = object.__new__(cls)
        control._owner_lease = owner_lease
        control._activation_capability = object()
        control.decisions = OwnerDecisionLock(owner_lease, _token=_CONTROL_TOKEN)
        return control

    def activation_coordinator(
        self,
        *,
        journals: JournalStore,
        pointers: CurrentPointerStore,
        candidate_validator: Callable[[JournalRecord, CurrentPointer, CurrentPointer | None], int],
    ) -> ActivationCoordinator:
        return ActivationCoordinator._from_owner_control(
            journals=journals,
            pointers=pointers,
            owner_lease=self._owner_lease,
            decision_lock=self.decisions,
            capability=self._activation_capability,
            candidate_validator=candidate_validator,
        )

    def reader_leases(self, pointers: CurrentPointerStore) -> ReaderLeaseRegistry:
        from unreal_rag.index.leases import ReaderLeaseRegistry

        return ReaderLeaseRegistry(
            pointers,
            owner_lease=self._owner_lease,
            decision_lock=self.decisions,
        )

    def garbage_collector(
        self,
        *,
        generations_root: Path,
        pointers: CurrentPointerStore,
        readers: ReaderLeaseRegistry,
    ) -> GenerationGarbageCollector:
        from unreal_rag.index.gc import GenerationGarbageCollector

        return GenerationGarbageCollector(
            generations_root=generations_root,
            pointers=pointers,
            readers=readers,
            owner_lease=self._owner_lease,
            decision_lock=self.decisions,
        )

    def backup_service(
        self,
        *,
        project_root: Path,
        pointers: CurrentPointerStore,
        limits: BackupLimits | None = None,
        fault_injector: Callable[[str], None] | None = None,
    ) -> BackupService:
        from unreal_rag.backup.service import BackupService

        return BackupService(
            project_root=project_root,
            pointers=pointers,
            owner_lease=self._owner_lease,
            decision_lock=self.decisions,
            limits=limits,
            fault_injector=fault_injector,
        )

    def service(self, tasks: TaskStore, journals: JournalStore | None = None) -> TaskService:
        return TaskService(tasks, journals, _control=self, _token=_CONTROL_TOKEN)

    def release(self) -> None:
        self._owner_lease.release()


class TaskService:
    """Owner-serialized persistent task/journal decision boundary."""

    def __init__(
        self,
        tasks: TaskStore,
        journals: JournalStore | None = None,
        *,
        _control: OwnerTaskControl,
        _token: object,
    ) -> None:
        if _token is not _CONTROL_TOKEN or not isinstance(_control, OwnerTaskControl):
            raise TypeError("TaskService must be created by OwnerTaskControl.service")
        self._decisions = _control.decisions
        self._activation_capability = _control._activation_capability
        self._tasks = tasks
        self._journals = journals
        self._workers = WorkerResultGate()

    @property
    def decision_lock(self) -> OwnerDecisionLock:
        return self._decisions

    @property
    def worker_diagnostics(self) -> tuple[WorkerDiagnostic, ...]:
        return self._workers.diagnostics

    def get(self, task_id: str) -> IndexTask:
        return self._tasks.read(task_id)

    def cancel(self, task_id: str, *, journal_id: str | None = None) -> IndexTask:
        with self._decisions:
            task = self._tasks.read(task_id)
            if task.status in _TERMINAL or task.status == "cancel_requested":
                return task
            journal = self._read_journal(journal_id)
            if journal is not None:
                self._bind(task, journal)
                if journal.state in _CUTOFF_STATES:
                    raise CancelTooLateError(task)
            elif task.status == "activating":
                raise ValueError("activating cancellation requires persistent journal authority")
            candidate = replace(
                task,
                status="cancel_requested",
                phase="cancelling",
                cancel_requested=True,
                activation_state=None,
            )
            return self._tasks.replace(task, candidate)

    def accept_worker_result(self, result: WorkerResult) -> bool:
        with self._decisions:
            try:
                current = self._tasks.read(result.task_id)
            except (KeyError, FileNotFoundError):
                self._workers.discard(result)
                return False
            return self._workers.accept(result, current_task=current)

    def finish_cancellation(
        self,
        task_id: str,
        *,
        finished_at: str,
        cleanup: Callable[[IndexTask], None],
    ) -> IndexTask:
        """Run cancellation cleanup and durably enter the immutable terminal state."""
        with self._decisions:
            task = self._tasks.read(task_id)
            if task.status == "cancelled":
                return task
            if task.status != "cancel_requested":
                raise ValueError("task cancellation was not requested")
            cleanup(task)
            cancelled = replace(
                task,
                status="cancelled",
                phase="cancelled",
                cancel_requested=False,
                activation_state=None,
                finished_at=finished_at,
            )
            persisted = self._tasks.replace(task, cancelled)
            if self._tasks.read(task_id) != persisted:
                raise ValueError("task cancellation was not durable")
            return persisted

    def activate(
        self,
        *,
        coordinator: ActivationCoordinator,
        journal_id: str,
        expected_previous: CurrentPointer | None,
        candidate: CurrentPointer,
        timestamp_provider: Callable[[], str],
        finished_at: str,
    ) -> JournalRecord | None:
        """Run the real activation coordinator and task transition under one Owner lock."""
        if not isinstance(coordinator, ActivationCoordinator) or not coordinator._is_authorized(
            self._decisions,
            self._activation_capability,
        ):
            raise TypeError("activation coordinator must be created by this OwnerTaskControl")
        with self._decisions:
            journal = self._read_journal(journal_id)
            assert journal is not None
            task = self._tasks.read(journal.task_id)
            self._bind(task, journal)
            if task.status == "cancel_requested":
                return None
            if task.status != "activating":
                raise ValueError("task is not activating")
            def observe_state(observed: JournalRecord) -> None:
                current = self._tasks.read(task.task_id)
                if current.status != "activating":
                    raise ValueError("task left activating during journal transition")
                self._tasks.replace(current, replace(current, activation_state=observed.state))

            activated = coordinator.activate(
                journal_id=journal_id,
                expected_previous=expected_previous,
                candidate=candidate,
                timestamp_provider=timestamp_provider,
                state_observer=observe_state,
            )
            if activated.state != "journal_completed" or self._read_journal(journal_id) != activated:
                raise ValueError("journal completion was not durable")
            latest = self._tasks.read(task.task_id)
            completed = replace(
                latest,
                status="completed",
                phase="completed",
                activation_state=None,
                finished_at=finished_at,
            )
            persisted = self._tasks.replace(latest, completed)
            if self._tasks.read(task.task_id) != persisted:
                raise ValueError("task completion was not durable")
            return activated

    def _read_journal(self, journal_id: str | None) -> JournalRecord | None:
        if journal_id is None:
            return None
        if self._journals is None:
            raise ValueError("persistent journal store is required")
        return self._journals.read(journal_id)

    @staticmethod
    def _bind(task: IndexTask, journal: JournalRecord) -> None:
        if (
            task.task_id != journal.task_id
            or task.owner_epoch != journal.owner_epoch
            or task.candidate_generation != journal.candidate_generation
        ):
            raise ValueError("task and journal fencing authority mismatch")
