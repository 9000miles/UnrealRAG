from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

import pytest
from unreal_rag.contracts.validation import ContractValidationError, validate_json_schema

ROOT = Path(__file__).parents[2]


def load(name: str) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads((ROOT / "contracts" / f"{name}.schema.json").read_text(encoding="utf-8")))


def assert_invalid(schema: dict[str, Any], value: object, *, root: dict[str, Any] | None = None) -> None:
    with pytest.raises(ContractValidationError):
        validate_json_schema(schema, value, root=root)


def layer(participation: str) -> dict[str, object]:
    base: dict[str, object] = {
        "participation": participation,
        "source_generation": "g0" if participation == "carry_forward" else None,
        "source_manifest_sha256": "a" * 64 if participation == "carry_forward" else None,
        "component_sha256": "b" * 64,
        "inventory_schema_version": 1,
        "contract_ids": ["c1"],
        "configured": participation != "canonical_empty",
        "freshness": "fresh" if participation != "canonical_empty" else "unavailable",
        "completeness": "complete" if participation != "canonical_empty" else "unsupported",
        "indexed_epoch": 1,
        "observed_epoch": 1,
    }
    return base


def preview(scope: str) -> dict[str, object]:
    text = layer("rebuild" if scope in {"all", "text"} else "carry_forward")
    assets = layer("rebuild" if scope in {"all", "assets"} else "carry_forward")
    return {
        "schema_version": 1,
        "receipt_id": "r1",
        "project_identity": "p1",
        "root_file_id": "root1",
        "config_sha256": "c" * 64,
        "inventory_sha256": "d" * 64,
        "raw_engine_identity": "UE_5.8",
        "contract_ids": ["c1"],
        "context_sha256": "f" * 64,
        "owner_epoch": 1,
        "capability_sha256": "9" * 64,
        "mode": "reconcile",
        "scope": scope,
        "estimate": {"documents": 1, "bytes": 10, "disk_bytes": 20, "tasks": 2},
        "excluded": {"count": 0, "reason_codes": []},
        "created_at": "2026-01-01T00:00:00Z",
        "expires_at": "2026-01-01T00:10:00Z",
        "nonce": "n1",
        "signature": "1" * 64,
        "baseline_generation": "g0",
        "baseline_manifest_sha256": "e" * 64,
        "text": text,
        "assets": assets,
    }


def test_preview_scope_participation_conditionals_and_nested_closure() -> None:
    schema = load("preview-receipt")
    for scope in ("all", "text", "assets"):
        validate_json_schema(schema, preview(scope))
    invalid = preview("all")
    cast(dict[str, object], invalid["assets"])["participation"] = "carry_forward"
    assert_invalid(schema, invalid)
    invalid = preview("text")
    cast(dict[str, object], invalid["assets"])["participation"] = "rebuild"
    assert_invalid(schema, invalid)
    invalid = preview("text")
    cast(dict[str, object], invalid["text"])["surprise"] = True
    assert_invalid(schema, invalid)


def center(mode: str) -> dict[str, object]:
    base: dict[str, object] = {
        "schema_version": 1,
        "raw_engine_identity": "UE_5.8",
        "embedding_contract_id": "embed-v1",
        "retrieval_contract_id": "retrieval-v1",
        "mode": mode,
        "limit": 10,
        "filters": {"language": ["cpp"], "path_prefix": "Source"},
        "strict": True,
        "evidence_requirements": json.loads((ROOT / "tests/fixtures/contracts/evidence-requirements.valid.json").read_text(encoding="utf-8")),
    }
    if mode in {"hybrid", "lexical", "symbol"}:
        base["query_text"] = "Actor"
    if mode in {"hybrid", "dense"}:
        base["query_vector"] = [0.1, 0.2]
    if mode == "symbol":
        base["symbol_query"] = "AActor"
    return base


def test_center_mode_query_conditionals_and_filter_closure() -> None:
    schema = load("center-search")
    for mode in ("hybrid", "lexical", "dense", "symbol"):
        validate_json_schema(schema, center(mode))
    for mode, missing in (("hybrid", "query_vector"), ("lexical", "query_text"), ("dense", "query_vector"), ("symbol", "symbol_query")):
        invalid = center(mode)
        invalid.pop(missing)
        assert_invalid(schema, invalid)
    invalid = center("lexical")
    cast(dict[str, object], invalid["filters"])["regex"] = ".*"
    assert_invalid(schema, invalid)


def task(status: str) -> dict[str, object]:
    value: dict[str, object] = {
        "schema_version": 1,
        "task_id": "t1",
        "task_type": "index_build",
        "project_identity": "p1",
        "status": status,
        "phase": ({"queued": "queued", "running": "indexing_text", "validating": "validating", "activating": "activating", "cancel_requested": "cancelling", "completed": "completed", "cancelled": "cancelled", "failed": "failed"}[status]),
        "progress": {"completed": 0, "total": 1},
        "created_at": "2026-01-01T00:00:00Z",
        "owner_epoch": 7,
        "started_at": None if status == "queued" else "2026-01-01T00:00:00Z",
        "finished_at": "2026-01-01T00:01:00Z" if status in {"completed", "cancelled", "failed"} else None,
        "cancel_requested": status == "cancel_requested",
        "error_code": "TASK_FAILED" if status == "failed" else None,
        "current_generation": "g1" if status == "completed" else "g0",
        "candidate_generation": "g1",
        "scope": "all",
        "baseline_generation": "g0",
        "text": {"participation": "rebuild", "source_generation": None},
        "assets": {"participation": "rebuild", "source_generation": None},
    }
    if status == "activating":
        value["activation_state"] = "sealed"
        value["phase"] = "activating"
    return value


def test_index_task_activation_and_status_phase_are_closed() -> None:
    schema = load("index-task")
    for status in ("queued", "running", "validating", "activating", "cancel_requested", "completed", "cancelled", "failed"):
        validate_json_schema(schema, task(status))
    invalid = task("activating")
    invalid.pop("activation_state")
    assert_invalid(schema, invalid)
    invalid = task("running")
    invalid["activation_state"] = "sealed"
    assert_invalid(schema, invalid)
    invalid = task("running")
    invalid["phase"] = "made_up"
    assert_invalid(schema, invalid)
    for status in ("running", "validating", "activating", "completed"):
        invalid = task(status)
        invalid["candidate_generation"] = None
        assert_invalid(schema, invalid)
        invalid = task(status)
        invalid["owner_epoch"] = None
        assert_invalid(schema, invalid)
    for status in ("queued", "running", "validating", "activating", "cancel_requested", "completed", "cancelled"):
        invalid = task(status)
        invalid["error_code"] = "BROKEN"
        assert_invalid(schema, invalid)
    invalid = task("completed")
    invalid["current_generation"] = "g-other"
    assert_invalid(schema, invalid)


def test_benchmark_claim_evidence_and_path_ownership() -> None:
    schema = load("benchmark-case")
    value = {
        "schema_version": 1,
        "case_id": "b1",
        "query": "where",
        "evidence_requirements": json.loads((ROOT / "tests/fixtures/contracts/evidence-requirements.valid.json").read_text(encoding="utf-8")),
        "expected_claims": [{"claim_key": "answer", "canonical_values": [True]}],
        "expected_evidence": [{
            "evidence_id": "e" * 64, "evidence_kind": "text", "source": "project",
            "source_identity": "project:p", "raw_engine_identity": "UE_5.8", "generation_id": "g1",
            "contract_ids": ["retrieval-v1"], "freshness": "fresh", "claim_key": "answer",
            "binding_key": "b1", "canonical_value_sha256": "f" * 64,
            "locator": {"locator_kind": "text", "relative_path": "Source/A.cpp", "line_start": 1, "line_end": 2, "content_sha256": "a" * 64},
        }],
        "expected_relationship_paths": [],
    }
    validate_json_schema(schema, value)
    invalid = deepcopy(value)
    cast(list[dict[str, object]], invalid["expected_evidence"])[0]["claim_key"] = "other"
    # JSON Schema validates each branch structurally; ownership to an existing expected
    # claim is a response-level semantic invariant checked by the benchmark consumer.
    validate_json_schema(schema, invalid)


def test_asset_export_definitions_are_closed_and_enum_bound() -> None:
    schema = load("asset-export")
    defs = schema["$defs"]
    for name in ("CapabilityInventory", "CapabilityDescriptor", "AssetTypeRequirement", "Guarantees", "AssetDocument", "AssetSnapshotProof"):
        definition = defs[name]
        assert definition["type"] == "object"
        assert definition["additionalProperties"] is False
    guarantee = defs["Guarantees"]
    valid = {"pagination": "snapshot_cursor_count_digest", "ordering": "stable_unique_key_asc", "snapshot": "editor_session_project", "dependency_consistency": "same_snapshot"}
    validate_json_schema(guarantee, valid, root=schema)
    assert_invalid(guarantee, {**valid, "pagination": "mystery"}, root=schema)
    assert_invalid(guarantee, {**valid, "unknown": True}, root=schema)


def test_result_and_locator_unions_reject_cross_branch_fields() -> None:
    schema = load("retrieval-result")
    result = {
        "result_type": "asset", "result_id": "r1", "source": "project_asset", "title": "T", "snippet": "S",
        "generation_id": "g1", "scores": {"fused": 1.0}, "contract_ids": ["r1"], "freshness": "fresh",
        "asset_type": "blueprint", "object_path": "/Game/A.A", "class_path": "/Script/Engine.Blueprint",
        "semantic_section": "variables", "editor_state": "saved", "asset_export_contract_id": "ae1", "dependencies_summary": [],
    }
    validate_json_schema(schema["$defs"]["Result"], result, root=schema)
    assert_invalid(schema["$defs"]["Result"], {**result, "relative_path": "Source/A.cpp"}, root=schema)
    text_locator = {
        "locator_kind": "text", "relative_path": "Source/A.cpp", "line_start": 1, "line_end": 2,
        "content_sha256": "a" * 64,
    }
    validate_json_schema(schema["$defs"]["EvidenceLocator"], text_locator, root=schema)
    assert_invalid(schema["$defs"]["EvidenceLocator"], {**text_locator, "object_path": "/Game/A.A"}, root=schema)


def test_remaining_wire_contracts_are_closed_and_branch_complete() -> None:
    envelope = load("common-envelope")
    validate_json_schema(envelope, {"schema_version": 1, "ok": True, "trace_id": "t", "data": {}})
    validate_json_schema(
        envelope,
        {
            "schema_version": 1,
            "ok": False,
            "trace_id": "t",
            "error": {"code": "INVALID_REQUEST", "message": "bad", "retryable": False, "details": {}},
        },
    )
    assert_invalid(envelope, {"schema_version": 1, "ok": True, "trace_id": "t", "error": {}})

    mcp = load("mcp-tools")
    request = center("lexical")
    request.pop("raw_engine_identity")
    request["project_root"] = None
    validate_json_schema(mcp, request)
    assert_invalid(mcp, {**request, "raw_engine_identity": "UE_5.8"})

    catalog = load("center-catalog")
    catalog_value = {
        "schema_version": 1,
        "catalog_generation": "cg1",
        "contract_ids": ["retrieval-v1"],
        "indexes": [
            {
                "raw_engine_identity": "UE_5.8",
                "storage_key": "ue-5.8",
                "generation_id": "g1",
                "manifest_sha256": "a" * 64,
                "contract_ids": ["retrieval-v1"],
                "freshness": "fresh",
                "published_at": "2026-01-01T00:00:00Z",
            }
        ],
        "generated_at": "2026-01-01T00:00:00Z",
    }
    validate_json_schema(catalog, catalog_value)
    invalid_catalog = deepcopy(catalog_value)
    cast(list[dict[str, object]], invalid_catalog["indexes"])[0]["unknown"] = True
    assert_invalid(catalog, invalid_catalog)

    release = load("release-manifest")
    release_value = {
        "schema_version": 1,
        "manifest_schema": "unreal-rag-release-v1",
        "sequence": 1,
        "channel": "stable",
        "cli_compatibility": ">=1",
        "runtime_version": "1.0.0",
        "python_compatibility": ">=3.12",
        "contract_ids": ["retrieval-v1"],
        "artifacts": [
            {
                "artifact_id": "runtime-win",
                "kind": "runtime",
                "version": "1.0.0",
                "platform": "windows-x64",
                "url": "https://example.invalid/runtime.zip",
                "bytes": 1,
                "sha256": "a" * 64,
                "revision": "r1",
                "contract_ids": ["retrieval-v1"],
                "minimum_disk_bytes": 1,
                "backends": ["cpu"],
            }
        ],
        "published_at": "2026-01-01T00:00:00Z",
        "signing_key_id": "release-key-1",
        "signature": "ed25519-signature",
    }
    validate_json_schema(release, release_value)
    invalid_release = deepcopy(release_value)
    cast(list[dict[str, object]], invalid_release["artifacts"])[0]["platform"] = "linux-x64"
    assert_invalid(release, invalid_release)
