from __future__ import annotations

import threading
import uuid

from datetime import datetime

from unreal_rag.index.preview import PreviewContext, PreviewReceipt, validate_preview_receipt
from unreal_rag.tasks.model import IndexTask, IndexTaskRequest


class IdempotencyConflictError(ValueError):
    error_code = "IDEMPOTENCY_KEY_CONFLICT"

    def __init__(self, idempotency_key: str) -> None:
        super().__init__("IDEMPOTENCY_KEY_CONFLICT")
        self.idempotency_key = idempotency_key


class TaskStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._by_task_id: dict[str, IndexTask] = {}
        self._by_idempotency_key: dict[str, IndexTask] = {}
        self._by_receipt_id: dict[str, IndexTask] = {}

    def _create_validated(self, request: IndexTaskRequest, *, idempotency_key: str, created_at: str) -> IndexTask:
        if not idempotency_key:
            raise ValueError("idempotency_key must be non-empty")
        with self._lock:
            existing = self._by_idempotency_key.get(idempotency_key)
            if existing is not None:
                if existing.request_sha256 == request.request_sha256:
                    return existing
                raise IdempotencyConflictError(idempotency_key)
            receipt_task = self._by_receipt_id.get(request.preview_receipt_id)
            if receipt_task is not None:
                raise IdempotencyConflictError(idempotency_key)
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
            )
            self._by_task_id[task.task_id] = task
            self._by_idempotency_key[idempotency_key] = task
            self._by_receipt_id[request.preview_receipt_id] = task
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

    def tasks(self) -> tuple[IndexTask, ...]:
        with self._lock:
            return tuple(sorted(self._by_task_id.values(), key=lambda task: task.task_id.encode("utf-8")))
