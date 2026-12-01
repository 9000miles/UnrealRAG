from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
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


def test_idempotency_binding_survives_store_reopen(tmp_path: Path) -> None:
    root = tmp_path / "tasks"
    first = TaskStore(root)._create_validated(
        request(), idempotency_key="key-reopen", created_at="2026-01-01T00:00:00Z"
    )
    reopened = TaskStore(root)
    assert reopened._create_validated(
        request(), idempotency_key="key-reopen", created_at="ignored"
    ) == first
    changed = replace(request(), preview_receipt_id="receipt-other")
    with pytest.raises(IdempotencyConflictError):
        reopened._create_validated(changed, idempotency_key="key-reopen", created_at="ignored")


def test_receipt_binding_survives_store_reopen(tmp_path: Path) -> None:
    root = tmp_path / "tasks"
    TaskStore(root)._create_validated(
        request(), idempotency_key="key-1", created_at="2026-01-01T00:00:00Z"
    )
    with pytest.raises(IdempotencyConflictError):
        TaskStore(root)._create_validated(
            request(), idempotency_key="key-2", created_at="ignored"
        )


def test_same_project_rejects_a_second_active_write_task_across_reopen(tmp_path: Path) -> None:
    root = tmp_path / "tasks"
    first = TaskStore(root)._create_validated(
        request(), idempotency_key="key-first", created_at="2026-01-01T00:00:00Z"
    )
    second_request = replace(request(), preview_receipt_id="receipt-2")
    with pytest.raises(ValueError, match=f"PROJECT_TASK_CONFLICT.*{first.task_id}"):
        TaskStore(root)._create_validated(
            second_request,
            idempotency_key="key-second",
            created_at="2026-01-01T00:00:01Z",
        )


def test_two_stale_store_instances_cannot_create_duplicate_bindings(tmp_path: Path) -> None:
    root = tmp_path / "tasks"
    first_store = TaskStore(root)
    stale_store = TaskStore(root)
    first = first_store._create_validated(
        request(), idempotency_key="key-shared", created_at="2026-01-01T00:00:00Z"
    )
    assert stale_store._create_validated(
        request(), idempotency_key="key-shared", created_at="ignored"
    ) == first
    assert len(TaskStore(root).tasks()) == 1


def test_direct_create_enforces_project_key_and_receipt_uniqueness(tmp_path: Path) -> None:
    root = tmp_path / "tasks"
    store = TaskStore(root)
    first_request = request()
    first = IndexTask(
        task_id="task-direct-1",
        request_sha256=first_request.request_sha256,
        task_type=first_request.task_type,
        project_identity=first_request.project_identity,
        preview_receipt_id=first_request.preview_receipt_id,
        scope=first_request.scope,
        baseline_generation=first_request.baseline_generation,
        text_participation=first_request.text_participation,
        text_source_generation=first_request.text_source_generation,
        asset_participation=first_request.asset_participation,
        asset_source_generation=first_request.asset_source_generation,
        created_at="2026-01-01T00:00:00Z",
        idempotency_key="key-direct-1",
    )
    assert store.create(first) == first

    def direct_task(*, task_id: str, project: str, receipt: str, key: str) -> IndexTask:
        changed = replace(first_request, project_identity=project, preview_receipt_id=receipt)
        return replace(
            first,
            task_id=task_id,
            request_sha256=changed.request_sha256,
            project_identity=project,
            preview_receipt_id=receipt,
            idempotency_key=key,
        )

    with pytest.raises(ValueError, match="PROJECT_TASK_CONFLICT"):
        TaskStore(root).create(
            direct_task(task_id="task-direct-2", project="project-1", receipt="receipt-2", key="key-2")
        )
    with pytest.raises(IdempotencyConflictError):
        TaskStore(root).create(
            direct_task(task_id="task-direct-3", project="project-2", receipt="receipt-3", key="key-direct-1")
        )
    with pytest.raises(IdempotencyConflictError):
        TaskStore(root).create(
            direct_task(task_id="task-direct-4", project="project-3", receipt="receipt-1", key="key-4")
        )


def test_task_store_reports_its_real_durability_level() -> None:
    assert TaskStore().durability_level == "best_effort"


def test_same_instance_idempotency_retry_returns_latest_task_state(tmp_path: Path) -> None:
    store = TaskStore(tmp_path / "tasks")
    queued = store._create_validated(
        request(), idempotency_key="key-live", created_at="2026-01-01T00:00:00Z"
    )
    running = replace(
        queued,
        status="running",
        phase="indexing_text",
        owner_epoch=1,
        candidate_generation="candidate-1",
        started_at="2026-01-01T00:00:30Z",
    )
    persisted = store.replace(queued, running)
    assert store._create_validated(request(), idempotency_key="key-live", created_at="ignored") == persisted


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("task_type", "index_reconcile"),
        ("project_identity", "project-drift"),
        ("preview_receipt_id", "receipt-drift"),
        ("scope", "assets"),
        ("baseline_generation", "generation-drift"),
        ("text_participation", "canonical_empty"),
        ("text_source_generation", "generation-drift"),
        ("asset_participation", "canonical_empty"),
        ("asset_source_generation", "generation-drift"),
    ],
)
def test_replace_rejects_every_request_authority_drift(
    tmp_path: Path,
    field: str,
    value: object,
) -> None:
    store = TaskStore(tmp_path / "tasks")
    queued = store._create_validated(
        request(), idempotency_key="key-live", created_at="2026-01-01T00:00:00Z"
    )
    with pytest.raises(ValueError):
        store.replace(queued, replace(queued, **{field: value}))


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
