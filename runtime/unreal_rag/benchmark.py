from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from .contracts.validation import ContractValidationError, validate_json_schema
from .evidence import normalize_evidence_requirements
from .relationship import path_identity, validate_relationship_locator


@dataclass(frozen=True, slots=True)
class BenchmarkCaseError(ValueError):
    message: str

    def __str__(self) -> str:
        return self.message


def load_benchmark_case(path: Path) -> dict[str, Any]:
    """Load one benchmark case and enforce its cross-object semantic authority."""
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise BenchmarkCaseError("benchmark case must be an object")
    schema_path = Path(__file__).parents[2] / "contracts" / "benchmark-case.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    try:
        validate_json_schema(schema, value)
    except ContractValidationError as error:
        raise BenchmarkCaseError(str(error)) from error
    _validate_semantics(cast(dict[str, Any], value))
    return cast(dict[str, Any], value)


def _validate_semantics(value: dict[str, Any]) -> None:
    try:
        requirements = normalize_evidence_requirements(cast(dict[str, Any], value["evidence_requirements"]))
    except (TypeError, ValueError) as error:
        raise BenchmarkCaseError(str(error)) from error
    claims = cast(list[dict[str, Any]], requirements["claims"])
    claims_by_key = {str(claim["claim_key"]): claim for claim in claims}
    if len(claims_by_key) != len(claims):
        raise BenchmarkCaseError("claim_key values must be unique")

    expected_claims = cast(list[dict[str, Any]], value["expected_claims"])
    for expected in expected_claims:
        if str(expected["claim_key"]) not in claims_by_key:
            raise BenchmarkCaseError("expected claim references a nonexistent claim")
    if [str(item["claim_key"]) for item in expected_claims] != sorted(
        (str(item["claim_key"]) for item in expected_claims), key=lambda item: item.encode("utf-8")
    ):
        raise BenchmarkCaseError("expected claims must use canonical claim_key ordering")

    declared_paths: dict[str, tuple[str, tuple[str, ...]]] = {}
    required_paths_by_claim: dict[str, list[dict[str, Any]]] = {}
    bindings_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for claim_key, claim in claims_by_key.items():
        required_paths_by_claim[claim_key] = cast(list[dict[str, Any]], claim["required_relationship_paths"])
        for binding in cast(list[dict[str, Any]], claim["evidence_bindings"]):
            binding_key = str(binding["binding_key"])
            owner = (claim_key, binding_key)
            if owner in bindings_by_key:
                raise BenchmarkCaseError("binding_key values must be unique within a claim")
            bindings_by_key[owner] = binding
            selector = cast(dict[str, Any], binding["locator_selector"])
            locator_kind = selector.get("locator_kind")
            if binding.get("evidence_kind") != locator_kind:
                raise BenchmarkCaseError("binding evidence_kind must equal locator_kind")
            if locator_kind == "relationship_path":
                path_id = str(selector["path_id"])
                edge_ids = _edge_ids(selector.get("edge_ids"))
                if path_id in declared_paths:
                    raise BenchmarkCaseError("relationship path_id must be unique")
                declared_paths[path_id] = (claim_key, edge_ids)

    seen_expected: set[str] = set()
    expected_paths = cast(list[dict[str, Any]], value["expected_relationship_paths"])
    canonical_path_order = sorted(
        expected_paths,
        key=lambda item: (len(cast(list[object], item["edge_ids"])), tuple(str(edge).encode("utf-8") for edge in cast(list[object], item["edge_ids"]))),
    )
    if expected_paths != canonical_path_order:
        raise BenchmarkCaseError("expected relationship paths must use canonical ordering")
    for expected in expected_paths:
        claim_key = str(expected["claim_key"])
        if claim_key not in claims_by_key:
            raise BenchmarkCaseError("relationship path references a nonexistent claim")
        path_id = str(expected["path_id"])
        if path_id in seen_expected:
            raise BenchmarkCaseError("expected relationship path_id must be unique")
        seen_expected.add(path_id)
        edge_ids = _edge_ids(expected.get("edge_ids"))
        expected_identity = path_identity(str(expected["relationship_contract_id"]), edge_ids)
        if path_id != expected_identity:
            raise BenchmarkCaseError("expected relationship path_id identity mismatch")
        declared = declared_paths.get(path_id)
        if declared is None:
            raise BenchmarkCaseError("expected relationship path was not declared")
        if declared != (claim_key, edge_ids):
            raise BenchmarkCaseError("expected relationship path ownership or ordered edge_ids mismatch")
        required = required_paths_by_claim[claim_key]
        matches = [
            item
            for item in required
            if item.get("start_endpoint_key") == expected.get("start_endpoint_key")
            and item.get("end_endpoint_key") == expected.get("end_endpoint_key")
            and item.get("allowed_relation_types") == expected.get("allowed_relation_types")
            and item.get("max_hops") == expected.get("max_hops")
        ]
        if len(matches) != 1:
            raise BenchmarkCaseError(
                "expected relationship path does not exactly match one claim required relationship path"
            )
        if len(edge_ids) > int(expected["max_hops"]):
            raise BenchmarkCaseError("expected relationship path exceeds required max_hops")

    if set(declared_paths) != seen_expected:
        raise BenchmarkCaseError("every declared relationship path must have one expectation")

    evidence = cast(list[dict[str, Any]], value["expected_evidence"])
    evidence_keys: list[tuple[bytes, bytes, bytes]] = []
    seen_evidence: set[str] = set()
    for item in evidence:
        claim_key = str(item["claim_key"])
        binding_key = str(item["binding_key"])
        matched_binding = bindings_by_key.get((claim_key, binding_key))
        if matched_binding is None:
            raise BenchmarkCaseError("expected evidence references a nonexistent claim binding")
        if item.get("evidence_kind") != matched_binding.get("evidence_kind"):
            raise BenchmarkCaseError("expected evidence kind does not match its binding")
        evidence_id = str(item["evidence_id"])
        if evidence_id in seen_evidence:
            raise BenchmarkCaseError("expected evidence_id must be unique")
        seen_evidence.add(evidence_id)
        locator = cast(dict[str, Any], item["locator"])
        if item.get("evidence_kind") == "relationship_path":
            embedded = item.get("relationship_path")
            if not isinstance(embedded, dict):
                raise BenchmarkCaseError("relationship expected evidence requires an embedded path")
            try:
                edges_value = embedded.get("edges")
                if not isinstance(edges_value, list):
                    raise TypeError("relationship path requires edges")
                edges = cast(list[dict[str, object]], edges_value)
                edge_authority = {
                    str(edge["edge_id"]): edge
                    for edge in edges
                    if edge.get("direction") == "forward" and isinstance(edge.get("edge_id"), str)
                }
                validate_relationship_locator(
                    locator, cast(dict[str, object], embedded), edge_authority=edge_authority
                )
            except (TypeError, ValueError) as error:
                raise BenchmarkCaseError(str(error)) from error
            declared = declared_paths.get(str(locator["path_id"]))
            if declared != (claim_key, _edge_ids(locator.get("edge_ids"))):
                raise BenchmarkCaseError("expected evidence relationship path ownership mismatch")
        evidence_keys.append((claim_key.encode("utf-8"), str(item["evidence_kind"]).encode("utf-8"), _canonical_bytes(locator)))
    if evidence_keys != sorted(evidence_keys) or len(evidence_keys) != len(set(evidence_keys)):
        raise BenchmarkCaseError("expected evidence must be canonically sorted and unique")


def _canonical_bytes(value: object) -> bytes:
    from .contracts.canonical import canonical_json_bytes

    return canonical_json_bytes(value)


def _edge_ids(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or any(not isinstance(item, str) or not item for item in value):
        raise BenchmarkCaseError("edge_ids must be a non-empty string array")
    result = tuple(value)
    if len(set(result)) != len(result):
        raise BenchmarkCaseError("edge_ids must be unique")
    return result
