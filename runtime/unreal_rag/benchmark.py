from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from .contracts.validation import ContractValidationError, validate_json_schema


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
    requirements = cast(dict[str, Any], value["evidence_requirements"])
    claims = cast(list[dict[str, Any]], requirements["claims"])
    claims_by_key = {str(claim["claim_key"]): claim for claim in claims}
    if len(claims_by_key) != len(claims):
        raise BenchmarkCaseError("claim_key values must be unique")

    for expected in cast(list[dict[str, Any]], value["expected_claims"]):
        if str(expected["claim_key"]) not in claims_by_key:
            raise BenchmarkCaseError("expected claim references a nonexistent claim")

    declared_paths: dict[str, tuple[str, tuple[str, ...]]] = {}
    for claim_key, claim in claims_by_key.items():
        for binding in cast(list[dict[str, Any]], claim["evidence_bindings"]):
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
    for expected in cast(list[dict[str, Any]], value["expected_relationship_paths"]):
        claim_key = str(expected["claim_key"])
        if claim_key not in claims_by_key:
            raise BenchmarkCaseError("relationship path references a nonexistent claim")
        path_id = str(expected["path_id"])
        if path_id in seen_expected:
            raise BenchmarkCaseError("expected relationship path_id must be unique")
        seen_expected.add(path_id)
        edge_ids = _edge_ids(expected.get("edge_ids"))
        declared = declared_paths.get(path_id)
        if declared is None:
            raise BenchmarkCaseError("expected relationship path was not declared")
        if declared != (claim_key, edge_ids):
            raise BenchmarkCaseError("expected relationship path ownership or ordered edge_ids mismatch")

    if set(declared_paths) != seen_expected:
        raise BenchmarkCaseError("every declared relationship path must have one expectation")


def _edge_ids(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or any(not isinstance(item, str) or not item for item in value):
        raise BenchmarkCaseError("edge_ids must be a non-empty string array")
    result = tuple(value)
    if len(set(result)) != len(result):
        raise BenchmarkCaseError("edge_ids must be unique")
    return result
