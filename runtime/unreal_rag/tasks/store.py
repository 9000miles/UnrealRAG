from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Self

from filelock import FileLock
from unreal_rag.contracts.canonical import canonical_json_bytes
from unreal_rag.index.preview import PreviewContext, PreviewReceipt, validate_preview_receipt
from unreal_rag.tasks.model import IndexTask, IndexTaskRequest


class IdempotencyConflictError(ValueError):
    error_code = "IDEMPOTENCY_KEY_CONFLICT"

    def __init__(self, idempotency_key: str) -> None:
        super().__init__("IDEMPOTENCY_KEY_CONFLICT")
        self.idempotency_key = idempotency_key


class ProjectTaskConflictError(ValueError):
    error_code = "PROJECT_TASK_CONFLICT"

    def __init__(self, task_id: str) -> None:
        super().__init__(f"PROJECT_TASK_CONFLICT: {task_id}")
        self.task_id = task_id


_ACTIVE_STATUSES = frozenset({"queued", "running", "validating", "activating", "cancel_requested"})
_REQUEST_FIELDS = (
    "task_type",
    "project_identity",
    "preview_receipt_id",
    "scope",
    "baseline_generation",
    "text_participation",
    "text_source_generation",
    "asset_participation",
    "asset_source_generation",
)


class TaskStore:
    def __init__(
        self,
        root: Path | None = None,
        *,
        fault_injector: Callable[[str], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._root = root
        self._file_lock = None if root is None else FileLock(str(root / ".task-store.lock"))
        self._fault = fault_injector or (lambda _point: None)
        self._by_task_id: dict[str, IndexTask] = {}
        self._by_idempotency_key: dict[str, IndexTask] = {}
        self._by_receipt_id: dict[str, IndexTask] = {}
        self._load_persistent_indexes()

    @property
    def durability_level(self) -> str:
        return "best_effort"

    def create(self, task: IndexTask) -> IndexTask:
        self._validate_request_binding(task)
        with self._mutation_guard():
            self._reload_persistent_indexes()
            if task.task_id in self._by_task_id:
                raise ValueError("task already exists")
            if task.idempotency_key is not None and task.idempotency_key in self._by_idempotency_key:
                raise IdempotencyConflictError(task.idempotency_key)
            if task.preview_receipt_id in self._by_receipt_id:
                raise IdempotencyConflictError(task.idempotency_key or task.preview_receipt_id)
            active = self._active_project_task(task.project_identity)
            if active is not None:
                raise ProjectTaskConflictError(active.task_id)
            persisted = self._persist(task)
            self._index_task(persisted)
            return persisted

    def _create_validated(self, request: IndexTaskRequest, *, idempotency_key: str, created_at: str) -> IndexTask:
        if not idempotency_key:
            raise ValueError("idempotency_key must be non-empty")
        with self._mutation_guard():
            self._reload_persistent_indexes()
            existing = self._by_idempotency_key.get(idempotency_key)
            if existing is not None:
                if existing.request_sha256 == request.request_sha256:
                    return existing
                raise IdempotencyConflictError(idempotency_key)
            receipt_task = self._by_receipt_id.get(request.preview_receipt_id)
            if receipt_task is not None:
                raise IdempotencyConflictError(idempotency_key)
            active = self._active_project_task(request.project_identity)
            if active is not None:
                raise ProjectTaskConflictError(active.task_id)
            task = IndexTask(
                task_id=uuid.uuid4().hex,
                request_sha256=request.request_sha256,
                task_type=request.task_type,
                project_identity=request.project_identity,
                preview_receipt_id=request.preview_receipt_id,
                scope=request.scope,
                baseline_generation=request.baseline_generation,
                text_participation=request.text_participation,
                text_source_generation=request.text_source_generation,
                asset_participation=request.asset_participation,
                asset_source_generation=request.asset_source_generation,
                created_at=created_at,
                idempotency_key=idempotency_key,
            )
            task = self._persist(task)
            self._index_task(task)
            return task

    def consume(
        self,
        request: IndexTaskRequest,
        receipt: PreviewReceipt,
        *,
        secret: bytes,
        now: datetime,
        current: PreviewContext,
        idempotency_key: str,
        created_at: str,
    ) -> IndexTask:
        with self._lock:
            existing = self._by_idempotency_key.get(idempotency_key)
            if existing is not None:
                if existing.request_sha256 == request.request_sha256:
                    return existing
                raise IdempotencyConflictError(idempotency_key)
            validate_preview_receipt(receipt, secret=secret, now=now, current=current)
            if request.preview_receipt_id != receipt.receipt_id:
                raise ValueError("task request must bind the consumed preview receipt")
            if request.project_identity != receipt.project_identity or request.scope != receipt.scope:
                raise ValueError("task request does not match preview receipt")
            if request.baseline_generation != receipt.baseline_generation:
                raise ValueError("task request baseline does not match preview receipt")
            for name, participation, source_generation in (
                ("text", request.text_participation, request.text_source_generation),
                ("assets", request.asset_participation, request.asset_source_generation),
            ):
                layer = getattr(receipt, name)
                if participation != layer["participation"] or source_generation != layer["source_generation"]:
                    raise ValueError(f"task request {name} provenance does not match preview receipt")
            return self._create_validated(request, idempotency_key=idempotency_key, created_at=created_at)

    def _active_project_task(self, project_identity: str) -> IndexTask | None:
        return next(
            (
                task
                for task in self._by_task_id.values()
                if task.project_identity == project_identity and task.status in _ACTIVE_STATUSES
            ),
            None,
        )

    @staticmethod
    def _validate_request_binding(task: IndexTask) -> None:
        try:
            request = IndexTaskRequest(
                task_type=task.task_type,
                project_identity=task.project_identity,
                preview_receipt_id=task.preview_receipt_id,
                scope=task.scope,
                baseline_generation=task.baseline_generation,
                text_participation=task.text_participation,
                text_source_generation=task.text_source_generation,
                asset_participation=task.asset_participation,
                asset_source_generation=task.asset_source_generation,
            )
        except ValueError as exc:
            raise ValueError("task request binding is invalid") from exc
        if request.request_sha256 != task.request_sha256:
            raise ValueError("task request binding is invalid")

    def _index_task(self, task: IndexTask) -> None:
        self._by_task_id[task.task_id] = task
        if task.idempotency_key is not None:
            self._by_idempotency_key[task.idempotency_key] = task
        self._by_receipt_id[task.preview_receipt_id] = task

    def _load_persistent_indexes(self) -> None:
        self._reload_persistent_indexes()

    def _reload_persistent_indexes(self) -> None:
        if self._root is None or not self._root.exists():
            return
        self._by_task_id.clear()
        self._by_idempotency_key.clear()
        self._by_receipt_id.clear()
        for path in self._root.glob("*.json"):
            task = self._read_path(path)
            if task.task_id in self._by_task_id:
                raise ValueError("duplicate persistent task identity")
            self._by_task_id[task.task_id] = task
            if task.idempotency_key is not None:
                existing_key = self._by_idempotency_key.get(task.idempotency_key)
                if existing_key is not None and existing_key.task_id != task.task_id:
                    raise ValueError("duplicate persistent idempotency binding")
                self._by_idempotency_key[task.idempotency_key] = task
            existing_receipt = self._by_receipt_id.get(task.preview_receipt_id)
            if existing_receipt is not None and existing_receipt.task_id != task.task_id:
                raise ValueError("duplicate persistent receipt binding")
            self._by_receipt_id[task.preview_receipt_id] = task

    def read(self, task_id: str) -> IndexTask:
        with self._lock:
            if self._root is None:
                try:
                    return self._by_task_id[task_id]
                except KeyError as exc:
                    raise KeyError("TASK_NOT_FOUND") from exc
            return self._read_path(self._path(task_id))

    def replace(self, expected: IndexTask, candidate: IndexTask) -> IndexTask:
        if expected.task_id != candidate.task_id:
            raise ValueError("task identity changed")
        if expected.idempotency_key != candidate.idempotency_key:
            raise ValueError("task request binding changed")
        if any(getattr(expected, field) != getattr(candidate, field) for field in _REQUEST_FIELDS):
            raise ValueError("task request binding changed")
        try:
            rebuilt = IndexTaskRequest(
                task_type=candidate.task_type,
                project_identity=candidate.project_identity,
                preview_receipt_id=candidate.preview_receipt_id,
                scope=candidate.scope,
                baseline_generation=candidate.baseline_generation,
                text_participation=candidate.text_participation,
                text_source_generation=candidate.text_source_generation,
                asset_participation=candidate.asset_participation,
                asset_source_generation=candidate.asset_source_generation,
            )
        except ValueError as exc:
            raise ValueError("task request binding changed") from exc
        if candidate.request_sha256 != rebuilt.request_sha256 or expected.request_sha256 != rebuilt.request_sha256:
            raise ValueError("task request binding changed")
        with self._mutation_guard():
            self._reload_persistent_indexes()
            current = self.read(expected.task_id)
            if current != expected:
                raise ValueError("task state precondition failed")
            persisted = self._persist(candidate)
            self._index_task(persisted)
            return persisted

    def tasks(self) -> tuple[IndexTask, ...]:
        with self._lock:
            if self._root is not None and self._root.exists():
                values = tuple(self._read_path(path) for path in self._root.glob("*.json"))
                return tuple(sorted(values, key=lambda task: task.task_id.encode("utf-8")))
            return tuple(sorted(self._by_task_id.values(), key=lambda task: task.task_id.encode("utf-8")))

    def _persist(self, task: IndexTask) -> IndexTask:
        if self._root is None:
            return task
        path = self._path(task.task_id)
        self._root.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        data = canonical_json_bytes(task.to_persistent_mapping()) + b"\n"
        with temporary.open("wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        self._fault("task_after_flush")
        os.replace(temporary, path)
        self._fault("task_after_replace")
        reread = self._read_path(path)
        self._fault("task_after_reread")
        if reread != task:
            raise ValueError("task reread mismatch")
        return reread

    def _mutation_guard(self) -> _MutationGuard:
        return _MutationGuard(self._lock, self._file_lock)

    def _path(self, task_id: str) -> Path:
        if not task_id or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in task_id):
            raise ValueError("task id is invalid")
        assert self._root is not None
        return self._root / f"{task_id}.json"

    @staticmethod
    def _read_path(path: Path) -> IndexTask:
        data = path.read_bytes()
        payload = data[:-1] if data.endswith(b"\n") else data
        if not payload or b"\n" in payload:
            raise ValueError("persistent task bytes must be canonical")
        raw = json.loads(payload.decode("utf-8"))
        if not isinstance(raw, dict) or canonical_json_bytes(raw) != payload:
            raise ValueError("persistent task bytes must be canonical")
        return IndexTask.from_persistent_mapping(raw)


class _MutationGuard:
    def __init__(self, thread_lock: threading.RLock, file_lock: FileLock | None) -> None:
        self._thread_lock = thread_lock
        self._file_lock = file_lock

    def __enter__(self) -> Self:
        self._thread_lock.acquire()
        try:
            if self._file_lock is not None:
                self._file_lock.acquire()
        except Exception:
            self._thread_lock.release()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if self._file_lock is not None:
                self._file_lock.release()
        finally:
            self._thread_lock.release()
