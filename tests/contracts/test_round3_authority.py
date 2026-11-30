from __future__ import annotations

import json
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path

import pytest
from unreal_rag.benchmark import BenchmarkCaseError, load_benchmark_case
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.evidence import validate_relationship_paths
from unreal_rag.index_preview import (
    AssetScopeDisabledError,
    PreviewDependencies,
    PreviewRequestHandler,
    PreviewService,
)
from unreal_rag.relationship import edge_identity, endpoint_key, path_identity, source_location_key


def _endpoint(name: str) -> dict[str, object]:
    return {
        "endpoint_kind": "text_symbol",
        "source_identity": "project:p",
        "canonical_locator": {"relative_path": f"Source/{name}.cpp", "line_start": 1, "line_end": 1},
        "semantic_identity": {"language": "cpp", "qualified_name": name, "signature": f"void {name}()"},
    }


def _path() -> dict[str, object]:
    source = _endpoint("A")
    target = _endpoint("B")
    location = {
        "location_kind": "text",
        "source_identity": "project:p",
        "relative_path": "Source/A.cpp",
        "line_start": 1,
        "line_end": 1,
        "parser_contract_id": "parser-v1",
        "content_sha256": "a" * 64,
    }
    edge: dict[str, object] = {
        "edge_id": "",
        "relation_type": "calls",
        "direction": "forward",
        "source_endpoint": source,
        "target_endpoint": target,
        "source_endpoint_key": endpoint_key(source),
        "target_endpoint_key": endpoint_key(target),
        "source_location": location,
        "generation_id": "g1",
        "source_identity": "project:p",
        "raw_engine_identity": "engine:1",
        "relationship_contract_id": "relationship-v1",
        "parser_contract_id": "parser-v1",
        "content_sha256": "a" * 64,
    }
    edge["edge_id"] = edge_identity("relationship-v1", edge)
    result: dict[str, object] = {
        "path_id": "",
        "relationship_contract_id": "relationship-v1",
        "start_endpoint_key": edge["source_endpoint_key"],
        "end_endpoint_key": edge["target_endpoint_key"],
        "edges": [edge],
        "hop_count": 1,
        "generation_id": "g1",
        "source_identity": "project:p",
        "raw_engine_identity": "engine:1",
    }
    result["path_id"] = path_identity("relationship-v1", [str(edge["edge_id"])])
    return result


def test_relationship_identity_authority_recomputes_every_identity() -> None:
    path = _path()
    edge = path["edges"][0]  # type: ignore[index]
    assert edge["source_endpoint_key"] == sha256_hex(edge["source_endpoint"])
    assert source_location_key(edge["source_location"]) == sha256_hex(edge["source_location"])
    required = [{
        "start_endpoint_key": path["start_endpoint_key"],
        "end_endpoint_key": path["end_endpoint_key"],
        "allowed_relation_types": ["calls"],
        "max_hops": 1,
    }]
    context = {"raw_engine_identity": "engine:1", "project_generation": "g1", "source_identities": ["project:p"]}
    validate_relationship_paths(required, [path], context)
    for target, key in (("edge", "edge_id"), ("path", "path_id"), ("source", "source_endpoint_key")):
        changed = deepcopy(path)
        if target == "path":
            changed[key] = "f" * 64
        else:
            changed["edges"][0][key] = "f" * 64  # type: ignore[index]
        with pytest.raises(ValueError, match="identity|key"):
            validate_relationship_paths(required, [changed], context)


def test_relationship_evidence_locator_must_equal_embedded_path() -> None:
    path = _path()
    edge_id = path["edges"][0]["edge_id"]  # type: ignore[index]
    locator = {
        "locator_kind": "relationship_path",
        "path_id": path["path_id"],
        "edge_ids": [edge_id],
        "start_endpoint_key": path["start_endpoint_key"],
        "end_endpoint_key": path["end_endpoint_key"],
    }
    from unreal_rag.relationship import validate_relationship_locator

    validate_relationship_locator(locator, path)
    for field, forged in (("path_id", "f" * 64), ("edge_ids", ["f" * 64]), ("end_endpoint_key", "f" * 64)):
        changed = {**locator, field: forged}
        with pytest.raises(ValueError, match="locator"):
            validate_relationship_locator(changed, path)


def test_benchmark_expected_evidence_is_closed_owned_sorted_and_path_bound(tmp_path: Path) -> None:
    path = _path()
    edge_id = path["edges"][0]["edge_id"]  # type: ignore[index]
    locator = {
        "locator_kind": "relationship_path",
        "path_id": path["path_id"],
        "edge_ids": [edge_id],
        "start_endpoint_key": path["start_endpoint_key"],
        "end_endpoint_key": path["end_endpoint_key"],
    }
    value = {
        "schema_version": 1,
        "case_id": "c1",
        "query": "q",
        "evidence_requirements": {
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
                        "contract_ids": ["relationship-v1"],
                        "path_id": path["path_id"],
                        "edge_ids": [edge_id],
                    },
                    "canonical_value": True,
                }],
                "required_relationship_paths": [{
                    "start_endpoint_key": path["start_endpoint_key"],
                    "end_endpoint_key": path["end_endpoint_key"],
                    "allowed_relation_types": ["calls"],
                    "max_hops": 1,
                }],
            }],
        },
        "expected_claims": [{"claim_key": "answer", "canonical_values": [True]}],
        "expected_evidence": [{
            "evidence_id": "b" * 64,
            "evidence_kind": "relationship_path",
            "source": "project",
            "source_identity": "project:p",
            "raw_engine_identity": "engine:1",
            "generation_id": "g1",
            "contract_ids": ["relationship-v1"],
            "freshness": "fresh",
            "claim_key": "answer",
            "binding_key": "b1",
            "canonical_value_sha256": "c" * 64,
            "locator": locator,
            "relationship_path": path,
        }],
        "expected_relationship_paths": [{
            "claim_key": "answer",
            "start_endpoint_key": path["start_endpoint_key"],
            "end_endpoint_key": path["end_endpoint_key"],
            "allowed_relation_types": ["calls"],
            "max_hops": 1,
            "relationship_contract_id": "relationship-v1",
            "path_id": path["path_id"],
            "edge_ids": [edge_id],
        }],
    }

    def load(candidate: object) -> None:
        target = tmp_path / "case.json"
        target.write_text(json.dumps(candidate), encoding="utf-8")
        load_benchmark_case(target)

    load(value)
    mutations = []
    unknown = deepcopy(value)
    unknown["expected_evidence"][0]["surprise"] = True  # type: ignore[index]
    mutations.append(unknown)
    wrong_owner = deepcopy(value)
    wrong_owner["expected_evidence"][0]["claim_key"] = "other"  # type: ignore[index]
    mutations.append(wrong_owner)
    forged = deepcopy(value)
    forged["expected_relationship_paths"][0]["path_id"] = "f" * 64  # type: ignore[index]
    mutations.append(forged)
    locator_mismatch = deepcopy(value)
    locator_mismatch["expected_evidence"][0]["locator"]["edge_ids"] = ["f" * 64]  # type: ignore[index]
    mutations.append(locator_mismatch)
    required_kind_mismatch = deepcopy(value)
    required_kind_mismatch["evidence_requirements"]["claims"][0]["required_evidence_kinds"] = ["text_span"]  # type: ignore[index]
    mutations.append(required_kind_mismatch)
    non_discovery_claim = deepcopy(value)
    non_discovery_claim["evidence_requirements"]["claims"][0]["claim_key"] = "__discovery__"  # type: ignore[index]
    non_discovery_claim["expected_claims"][0]["claim_key"] = "__discovery__"  # type: ignore[index]
    non_discovery_claim["expected_evidence"][0]["claim_key"] = "__discovery__"  # type: ignore[index]
    non_discovery_claim["expected_relationship_paths"][0]["claim_key"] = "__discovery__"  # type: ignore[index]
    mutations.append(non_discovery_claim)
    required_path_mismatch = deepcopy(value)
    required_path_mismatch["expected_relationship_paths"][0]["max_hops"] = 2  # type: ignore[index]
    mutations.append(required_path_mismatch)
    forged_embedded_endpoint = deepcopy(value)
    forged_embedded_endpoint["expected_evidence"][0]["relationship_path"]["end_endpoint_key"] = "forged"  # type: ignore[index]
    mutations.append(forged_embedded_endpoint)
    forged_embedded_hop = deepcopy(value)
    forged_embedded_hop["expected_evidence"][0]["relationship_path"]["hop_count"] = 2  # type: ignore[index]
    mutations.append(forged_embedded_hop)
    for invalid in mutations:
        with pytest.raises(BenchmarkCaseError):
            load(invalid)


def test_production_preview_request_handler_cannot_bypass_fail_fast() -> None:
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
    handler = PreviewRequestHandler(PreviewService(deps))
    with pytest.raises(AssetScopeDisabledError):
        handler.handle({"project": "P", "scope": "assets"})
    assert calls == ["config"]
    assert handler.handle({"project": "P", "scope": "text"}) == {"receipt_id": "r1"}
    assert calls == ["config", "config", "canonical", "schedule", "persist", "receipt"]
