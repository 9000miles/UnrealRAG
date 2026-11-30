from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from unreal_rag.index.preview import PreviewContext, PreviewReceipt, PreviewStaleError, create_preview_receipt
from unreal_rag.tasks.model import IndexTask, IndexTaskRequest
from unreal_rag.tasks.store import IdempotencyConflictError, TaskStore


def request(*, scope: str = "text") -> IndexTaskRequest:
    return IndexTaskRequest(
        task_type="index_build",
        project_identity="project-1",
        preview_receipt_id="receipt-1",
        scope=scope,
        baseline_generation="generation-1",
        text_participation="rebuild",
        text_source_generation=None,
        asset_participation="carry_forward",
        asset_source_generation="generation-1",
    )


def test_same_key_and_canonical_request_return_same_task() -> None:
    store = TaskStore()
    first = store._create_validated(request(), idempotency_key="key-1", created_at="2026-01-01T00:00:00Z")
    second = store._create_validated(request(), idempotency_key="key-1", created_at="ignored")
    assert second is first
    assert first.request_sha256 == request().request_sha256


def test_same_key_with_different_request_fails_closed() -> None:
    store = TaskStore()
    store._create_validated(request(), idempotency_key="key-1", created_at="2026-01-01T00:00:00Z")
    with pytest.raises(IdempotencyConflictError) as caught:
        store._create_validated(
            IndexTaskRequest(
                task_type="index_build",
                project_identity="project-1",
                preview_receipt_id="receipt-2",
                scope="text",
                baseline_generation="generation-1",
                text_participation="rebuild",
                text_source_generation=None,
                asset_participation="carry_forward",
                asset_source_generation="generation-1",
            ),
            idempotency_key="key-1",
            created_at="2026-01-01T00:00:01Z",
        )
    assert caught.value.error_code == "IDEMPOTENCY_KEY_CONFLICT"


def test_receipt_can_only_be_consumed_by_one_idempotency_key() -> None:
    store = TaskStore()
    current, receipt, build_request, now = valid_receipt_inputs()
    first = consume_valid_receipt(store, "key-1", current, receipt, build_request, now)
    assert consume_valid_receipt(store, "key-1", current, receipt, build_request, now) is first
    with pytest.raises(IdempotencyConflictError):
        consume_valid_receipt(store, "key-2", current, receipt, build_request, now)
    assert len(store.tasks()) == 1


def test_concurrent_receipt_consumption_with_different_keys_creates_one_task() -> None:
    store = TaskStore()
    current, receipt, build_request, now = valid_receipt_inputs()

    def consume(index: int) -> str:
        try:
            return consume_valid_receipt(
                store, f"key-{index}", current, receipt, build_request, now
            ).task_id
        except IdempotencyConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(consume, range(32)))
    assert len({result for result in results if result != "conflict"}) == 1
    assert results.count("conflict") == 31
    assert len(store.tasks()) == 1


def test_concurrent_creation_is_atomic() -> None:
    store = TaskStore()
    with ThreadPoolExecutor(max_workers=8) as executor:
        tasks = list(
            executor.map(
                lambda _: store._create_validated(request(), idempotency_key="key-1", created_at="2026-01-01T00:00:00Z"),
                range(32),
            )
        )
    assert len({task.task_id for task in tasks}) == 1
    assert len(store.tasks()) == 1


def test_queued_task_mapping_conforms_to_machine_schema() -> None:
    task = TaskStore()._create_validated(
        request(), idempotency_key="key-schema", created_at="2026-01-01T00:00:00Z"
    )
    schema_path = Path(__file__).parents[2] / "contracts" / "index-task.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors = sorted(Draft202012Validator(schema).iter_errors(task.to_mapping()), key=lambda error: list(error.path))
    assert errors == []


def test_request_rejects_invalid_layer_provenance() -> None:
    with pytest.raises(ValueError, match="carry_forward"):
        IndexTaskRequest(
            task_type="index_build",
            project_identity="project-1",
            preview_receipt_id="receipt-1",
            scope="text",
            baseline_generation="generation-1",
            text_participation="rebuild",
            text_source_generation=None,
            asset_participation="carry_forward",
            asset_source_generation=None,
        )
    with pytest.raises(ValueError, match="canonical_empty"):
        IndexTaskRequest(
            task_type="index_build",
            project_identity="project-1",
            preview_receipt_id="receipt-1",
            scope="text",
            baseline_generation=None,
            text_participation="rebuild",
            text_source_generation=None,
            asset_participation="canonical_empty",
            asset_source_generation="generation-1",
        )
    with pytest.raises(ValueError, match="initial|baseline"):
        IndexTaskRequest(
            task_type="index_build",
            project_identity="project-1",
            preview_receipt_id="receipt-1",
            scope="text",
            baseline_generation=None,
            text_participation="rebuild",
            text_source_generation=None,
            asset_participation="carry_forward",
            asset_source_generation="generation-1",
        )


def receipt_context() -> PreviewContext:
    digest = "a" * 64
    layer = {
        "participation": "rebuild",
        "source_generation": None,
        "source_manifest_sha256": None,
        "component_sha256": digest,
        "inventory_schema_version": 1,
        "contract_ids": ["contract-v1"],
        "configured": True,
        "freshness": "fresh",
        "completeness": "complete",
        "indexed_epoch": 1,
        "observed_epoch": 1,
    }
    return PreviewContext(
        project_identity="project-1",
        root_file_id="root-1",
        config_sha256=digest,
        inventory_sha256=digest,
        raw_engine_identity="5.8",
        contract_ids=("contract-v1",),
        mode="rebuild",
        scope="all",
        baseline_generation=None,
        baseline_manifest_sha256=None,
        owner_epoch=1,
        capability_sha256=digest,
        estimate={"documents": 1, "bytes": 1, "disk_bytes": 1, "tasks": 1},
        excluded={"count": 0, "reason_codes": []},
        text=layer,
        assets=layer,
    )


def valid_receipt_inputs() -> tuple[PreviewContext, PreviewReceipt, IndexTaskRequest, datetime]:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    current = receipt_context()
    receipt = create_preview_receipt(
        current,
        secret=b"receipt-secret",
        created_at=now,
        expires_at=now + timedelta(minutes=5),
        nonce="nonce-1",
    )
    build_request = IndexTaskRequest(
        task_type="index_build",
        project_identity="project-1",
        preview_receipt_id=receipt.receipt_id,
        scope="all",
        baseline_generation=None,
        text_participation="rebuild",
        text_source_generation=None,
        asset_participation="rebuild",
        asset_source_generation=None,
    )
    return current, receipt, build_request, now


def consume_valid_receipt(
    store: TaskStore,
    idempotency_key: str,
    current: PreviewContext,
    receipt: PreviewReceipt,
    build_request: IndexTaskRequest,
    now: datetime,
) -> IndexTask:
    return store.consume(
        build_request,
        receipt,
        secret=b"receipt-secret",
        now=now,
        current=current,
        idempotency_key=idempotency_key,
        created_at="2026-01-01T00:00:00Z",
    )


def test_failed_receipt_validation_does_not_consume_it() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    current = receipt_context()
    receipt = create_preview_receipt(
        current, secret=b"receipt-secret", created_at=now, expires_at=now + timedelta(minutes=5), nonce="nonce-1"
    )
    build_request = IndexTaskRequest(
        task_type="index_build",
        project_identity="project-1",
        preview_receipt_id=receipt.receipt_id,
        scope="all",
        baseline_generation=None,
        text_participation="rebuild",
        text_source_generation=None,
        asset_participation="rebuild",
        asset_source_generation=None,
    )
    store = TaskStore()
    with pytest.raises(PreviewStaleError):
        store.consume(
            build_request,
            receipt,
            secret=b"wrong-secret",
            now=now,
            current=current,
            idempotency_key="key-failed",
            created_at="2026-01-01T00:00:00Z",
        )
    task = store.consume(
        build_request,
        receipt,
        secret=b"receipt-secret",
        now=now,
        current=current,
        idempotency_key="key-success",
        created_at="2026-01-01T00:00:00Z",
    )
    assert task.preview_receipt_id == receipt.receipt_id
    assert len(store.tasks()) == 1


def test_request_rejects_invalid_scope_participation() -> None:
    with pytest.raises(ValueError):
        request(scope="all")
