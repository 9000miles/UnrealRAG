from __future__ import annotations

import json
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

import pytest
from unreal_rag.benchmark import BenchmarkCaseError, load_benchmark_case
from unreal_rag.contracts.validation import ContractValidationError, validate_json_schema
from unreal_rag.evidence import (
    assess_evidence,
    validate_evidence_references,
    validate_relationship_paths,
)
from unreal_rag.index_preview import AssetScopeDisabledError, PreviewDependencies, PreviewService
from unreal_rag.relationship import edge_identity, endpoint_key, path_identity

ROOT = Path(__file__).parents[2]


def schema(name: str) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads((ROOT / "contracts" / f"{name}.schema.json").read_text(encoding="utf-8")))


def assert_bad(value_schema: dict[str, Any], value: object, *, root: dict[str, Any] | None = None) -> None:
    with pytest.raises(ContractValidationError):
        validate_json_schema(value_schema, value, root=root)


def test_draft_2020_constraints_and_symbol_location_are_enforced() -> None:
    constraints = {
        "type": "object", "additionalProperties": False,
        "properties": {
            "digest": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "name": {"type": "string", "minLength": 1},
            "count": {"type": "integer", "minimum": 0},
            "at": {"type": "string", "format": "date-time"},
        },
        "required": ["digest", "name", "count", "at"],
    }
    valid = {"digest": "a" * 64, "name": "x", "count": 0, "at": "2026-01-01T00:00:00Z"}
    validate_json_schema(constraints, valid)
    for key, bad in (("digest", "xyz"), ("name", ""), ("count", -1), ("at", "not-a-date")):
        changed = {**valid, key: bad}
        assert_bad(constraints, changed)

    retrieval = schema("retrieval-result")
    symbol = cast(dict[str, Any], retrieval["$defs"]["Result"]["oneOf"][1])
    location = cast(dict[str, Any], symbol["properties"]["definition_location"])
    assert location.get("additionalProperties") is False
    assert location.get("required")
    assert_bad(location, {"relative_path": "A.cpp", "line": 1, "surprise": True})


def benchmark_case() -> dict[str, object]:
    return {
        "schema_version": 1, "case_id": "c1", "query": "q",
        "evidence_requirements": {
            "profile": "claim_support", "claims": [{
                "claim_key": "answer", "required_evidence_kinds": ["relationship_path"],
                "evidence_bindings": [{
                    "binding_key": "b1", "evidence_kind": "relationship_path",
                    "locator_selector": {
                        "locator_kind": "relationship_path", "source_identity": "project:p",
                        "generation_id": "g1", "contract_ids": ["c1"], "path_id": "p1", "edge_ids": ["e1", "e2"],
                    }, "canonical_value": "yes",
                }],
                "required_relationship_paths": [{
                    "start_endpoint_key": "A", "end_endpoint_key": "C", "allowed_relation_types": ["calls"], "max_hops": 2,
                }],
            }]},
        "expected_claims": [{"claim_key": "answer", "canonical_values": ["yes"]}],
        "expected_relationship_paths": [{
            "claim_key": "answer", "start_endpoint_key": "A", "end_endpoint_key": "C",
            "allowed_relation_types": ["calls"], "max_hops": 2, "path_id": "p1", "edge_ids": ["e1", "e2"],
        }],
    }


@pytest.mark.parametrize("mutation", ["missing_claim", "wrong_kind", "unknown_path", "duplicate_edge", "empty_edge"])
def test_benchmark_loader_enforces_cross_object_authority(tmp_path: Path, mutation: str) -> None:
    value = benchmark_case()
    if mutation == "missing_claim":
        cast(list[dict[str, object]], value["expected_claims"])[0]["claim_key"] = "missing"
    elif mutation == "wrong_kind":
        binding = cast(list[dict[str, Any]], cast(list[dict[str, Any]], cast(dict[str, Any], value["evidence_requirements"])["claims"])[0]["evidence_bindings"])[0]
        binding["evidence_kind"] = "text"
    elif mutation == "unknown_path":
        cast(list[dict[str, object]], value["expected_relationship_paths"])[0]["path_id"] = "other"
    elif mutation == "duplicate_edge":
        cast(list[dict[str, object]], value["expected_relationship_paths"])[0]["edge_ids"] = ["e1", "e1"]
    else:
        cast(list[dict[str, object]], value["expected_relationship_paths"])[0]["edge_ids"] = []
    path = tmp_path / "case.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(BenchmarkCaseError):
        load_benchmark_case(path)


def test_reference_partition_rejects_orphan_and_cross_group_duplicates() -> None:
    with pytest.raises(ValueError, match="orphan"):
        validate_evidence_references(["e1", "e2"], [{"evidence_ids": ["e1"]}], [], [])
    with pytest.raises(ValueError, match="multiple valid groups"):
        validate_evidence_references(["e1"], [{"evidence_ids": ["e1"]}, {"evidence_ids": ["e1"]}], [], [])
    with pytest.raises(ValueError, match="multiple valid groups"):
        validate_evidence_references(
            ["e1"], [{"evidence_ids": ["e1"]}],
            [{"groups": [{"evidence_ids": ["e1"]}]}], [],
        )


def _round2_endpoint(name: str) -> dict[str, object]:
    return {
        "endpoint_kind": "text_symbol", "source_identity": "project:p",
        "canonical_locator": {"relative_path": f"{name}.cpp", "line_start": 1, "line_end": 1},
        "semantic_identity": {"language": "cpp", "qualified_name": name, "signature": f"void {name}()"},
    }


def _seal_round2_path(path: dict[str, object]) -> None:
    contract_id = cast(str, path["relationship_contract_id"])
    for edge in cast(list[dict[str, object]], path["edges"]):
        source = _round2_endpoint(cast(str, edge["source_endpoint_key"]))
        target = _round2_endpoint(cast(str, edge["target_endpoint_key"]))
        edge.update(
            direction="forward", source_endpoint=source, target_endpoint=target,
            source_endpoint_key=endpoint_key(source), target_endpoint_key=endpoint_key(target),
            relationship_contract_id=contract_id,
        )
        edge["edge_id"] = edge_identity(contract_id, edge)
    edges = cast(list[dict[str, object]], path["edges"])
    path["start_endpoint_key"] = edges[0]["source_endpoint_key"]
    path["end_endpoint_key"] = edges[-1]["target_endpoint_key"]
    path["path_id"] = path_identity(contract_id, [cast(str, edge["edge_id"]) for edge in edges])


def test_relationship_path_requires_ordered_continuous_allowed_edges_and_asset_context() -> None:
    path = {
        "path_id": "p1", "relationship_contract_id": "rc1", "start_endpoint_key": "A", "end_endpoint_key": "C",
        "hop_count": 2, "generation_id": "g1", "source_identity": "project:p", "raw_engine_identity": "engine:1",
        "edges": [
            {
                "edge_id": "e1", "relation_type": "calls", "source_endpoint_key": "A", "target_endpoint_key": "B",
                "generation_id": "g1", "source_identity": "project:p", "raw_engine_identity": "engine:1",
                "source_location": {"location_kind": "text", "source_identity": "project:p", "relative_path": "A.cpp", "line_start": 1, "line_end": 1, "parser_contract_id": "pc1", "content_sha256": "a" * 64},
            },
            {
                "edge_id": "e2", "relation_type": "calls", "source_endpoint_key": "B", "target_endpoint_key": "C",
                "generation_id": "g1", "source_identity": "project:p", "raw_engine_identity": "engine:1",
                "source_location": {"location_kind": "asset", "source_identity": "project:p", "asset_identity": "asset:1", "object_path": "/Game/A", "semantic_section": "graph", "asset_export_contract_id": "ac1", "capability_id": "blueprint.structure.v1", "source_digest": "b" * 64, "snapshot_proof_sha256": "c" * 64},
            },
        ],
    }
    _seal_round2_path(path)
    required = [{"start_endpoint_key": path["start_endpoint_key"], "end_endpoint_key": path["end_endpoint_key"], "allowed_relation_types": ["calls"], "max_hops": 2}]
    context = {
        "raw_engine_identity": "engine:1", "project_generation": "g1", "source_identities": ["project:p"],
        "asset_manifest": {"asset:1": {"asset_export_contract_id": "ac1", "source_digest": "b" * 64, "snapshot_proof_sha256": "c" * 64}},
    }
    validate_relationship_paths(required, [path], context)
    for mutation in ("order", "relation", "hops", "asset_digest"):
        changed = deepcopy(path)
        changed_context = deepcopy(context)
        if mutation == "order":
            cast(list[object], changed["edges"]).reverse()
        elif mutation == "relation":
            cast(list[dict[str, object]], changed["edges"])[1]["relation_type"] = "inherits"
        elif mutation == "hops":
            changed["hop_count"] = 3
        else:
            cast(dict[str, dict[str, object]], changed_context["asset_manifest"])["asset:1"]["source_digest"] = "d" * 64
        with pytest.raises(ValueError):
            validate_relationship_paths(required, [changed], changed_context)


def test_retrieval_schema_defines_closed_relationship_path_and_source_location() -> None:
    retrieval = schema("retrieval-result")
    for name in ("RelationshipPath", "RelationshipEdge", "SourceLocation"):
        assert name in retrieval["$defs"]
    validate_json_schema(retrieval["properties"]["relationship_paths"], [], root=retrieval)


def test_assessment_validates_relationship_items_with_applied_asset_context() -> None:
    requirements: dict[str, Any] = {
        "profile": "claim_support",
        "claims": [{
            "claim_key": "answer",
            "required_evidence_kinds": ["relationship_path"],
            "evidence_bindings": [{
                "binding_key": "b1",
                "evidence_kind": "relationship_path",
                "locator_selector": {
                    "locator_kind": "relationship_path",
                    "source_identity": "project:p",
                    "generation_id": "g1",
                    "contract_ids": ["rc1"],
                    "path_id": "p1",
                    "edge_ids": ["e1"],
                },
                "canonical_value": True,
                "canonical_value_sha256": "d" * 64,
            }],
            "required_relationship_paths": [{
                "start_endpoint_key": "A", "end_endpoint_key": "B",
                "allowed_relation_types": ["calls"], "max_hops": 1,
            }],
        }],
    }
    relationship_path = {
        "path_id": "p1", "relationship_contract_id": "rc1",
        "start_endpoint_key": "A", "end_endpoint_key": "B", "hop_count": 1,
        "generation_id": "g1", "source_identity": "project:p", "raw_engine_identity": "engine:1",
        "edges": [{
            "edge_id": "e1", "relation_type": "calls", "source_endpoint_key": "A", "target_endpoint_key": "B",
            "generation_id": "g1", "source_identity": "project:p", "raw_engine_identity": "engine:1",
            "source_location": {
                "location_kind": "asset", "source_identity": "project:p", "asset_identity": "asset:1",
                "object_path": "/Game/A", "semantic_section": "graph", "asset_export_contract_id": "ac1",
                "capability_id": "blueprint.structure.v1", "source_digest": "b" * 64,
                "snapshot_proof_sha256": "c" * 64,
            },
        }],
    }
    _seal_round2_path(relationship_path)
    edge_id = cast(str, cast(list[dict[str, object]], relationship_path["edges"])[0]["edge_id"])
    path_id = cast(str, relationship_path["path_id"])
    start_key = cast(str, relationship_path["start_endpoint_key"])
    end_key = cast(str, relationship_path["end_endpoint_key"])
    requirements["claims"][0]["evidence_bindings"][0]["locator_selector"].update(
        path_id=path_id, edge_ids=[edge_id], start_endpoint_key=start_key, end_endpoint_key=end_key,
    )
    requirements["claims"][0]["required_relationship_paths"][0].update(start_endpoint_key=start_key, end_endpoint_key=end_key)
    item: dict[str, object] = {
        "evidence_id": "opaque-e1", "evidence_kind": "relationship_path", "claim_key": "answer", "binding_key": "b1",
        "canonical_value_sha256": "d" * 64, "source_identity": "project:p", "generation_id": "g1",
        "raw_engine_identity": "engine:1", "contract_ids": ["rc1"], "freshness": "fresh",
        "locator": {"locator_kind": "relationship_path", "path_id": path_id, "edge_ids": [edge_id], "start_endpoint_key": start_key, "end_endpoint_key": end_key}, "relationship_path": relationship_path,
    }
    context = {
        "raw_engine_identity": "engine:1", "project_generation": "g1", "source_identities": ["project:p"],
        "retrieval_contract_id": "rc1",
        "asset_manifest": {"asset:1": {
            "asset_export_contract_id": "ac1", "source_digest": "b" * 64, "snapshot_proof_sha256": "c" * 64,
        }},
    }
    result = assess_evidence(requirements, [item], context=context)
    assert result["evidence_status"] == "sufficient", result
    bad_context = deepcopy(context)
    cast(dict[str, dict[str, object]], bad_context["asset_manifest"])["asset:1"]["source_digest"] = "f" * 64
    assessment = assess_evidence(requirements, [item], context=bad_context)
    assert assessment["evidence_status"] == "insufficient"
    assert "CONTENT_DIGEST_MISMATCH" in assessment["reason_codes"]


def test_real_preview_service_checks_before_every_side_effect() -> None:
    calls: list[str] = []

    def load_config(_project: str) -> dict[str, object]:
        calls.append("config")
        return {"asset_types": []}

    def build_receipt(
        _project: str, _scope: str, _config: Mapping[str, object]
    ) -> Mapping[str, object]:
        calls.append("receipt")
        return {"receipt_id": "r1"}

    deps = PreviewDependencies(
        load_effective_config=load_config,
        build_receipt=build_receipt,
        project_canonical_empty=lambda project: calls.append("canonical"),
        schedule_build=lambda project: calls.append("schedule"),
        persist_task=lambda project: calls.append("persist"),
    )
    service = PreviewService(deps)
    with pytest.raises(AssetScopeDisabledError):
        service.create("P", "assets")
    assert calls == ["config"]
    assert service.create("P", "text") == {"receipt_id": "r1"}
    assert calls == ["config", "config", "canonical", "schedule", "persist", "receipt"]
