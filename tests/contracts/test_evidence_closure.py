from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

import pytest
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.evidence import (
    assess_evidence,
    discovery_projection,
    evidence_id,
    evidence_requirements_digest,
    normalize_evidence_requirements,
)

ROOT = Path(__file__).parents[2]


def requirements() -> dict[str, object]:
    return cast(dict[str, object], json.loads((ROOT / "tests/fixtures/contracts/evidence-requirements.valid.json").read_text(encoding="utf-8")))


def context() -> dict[str, object]:
    return {
        "raw_engine_identity": "UE_5.8",
        "source_identities": ["project:p"],
        "project_generation": "g1",
        "engine_generation": None,
        "retrieval_contract_id": "retrieval-v1",
    }


def text_item(**changes: object) -> dict[str, object]:
    value: dict[str, object] = {
        "result_id": "r1",
        "evidence_kind": "text",
        "source": "project",
        "source_identity": "project:p",
        "raw_engine_identity": "UE_5.8",
        "generation_id": "g1",
        "contract_ids": ["retrieval-v1"],
        "freshness": "fresh",
        "claim_key": "answer",
        "binding_key": "b1",
        "canonical_value_sha256": "",
        "locator": {
            "locator_kind": "text",
            "relative_path": "Source/A.cpp",
            "line_start": 1,
            "line_end": 2,
            "content_sha256": "a" * 64,
        },
    }
    value.update(changes)
    return value


def finalize(value: dict[str, object]) -> dict[str, object]:
    value = deepcopy(value)
    value["evidence_id"] = evidence_id(value)
    return value


def test_digest_binds_applied_context_and_normalized_requirements() -> None:
    normalized = normalize_evidence_requirements(requirements())
    digest = evidence_requirements_digest(normalized, context())
    assert digest == sha256_hex({"requirements": normalized, "context": context()})
    changed = context()
    changed["project_generation"] = "g2"
    assert evidence_requirements_digest(normalized, changed) != digest


def test_claim_item_validates_identity_generation_contract_digest_and_required_kind() -> None:
    normalized = normalize_evidence_requirements(requirements())
    claims = cast(list[dict[str, Any]], normalized["claims"])
    canonical = cast(list[dict[str, Any]], claims[0]["evidence_bindings"])[0]["canonical_value_sha256"]
    valid = text_item(canonical_value_sha256=canonical)
    assessment = assess_evidence(normalized, [finalize(valid)], context=context())
    assert assessment["evidence_status"] == "sufficient"

    broken = text_item(
        canonical_value_sha256=canonical,
        source_identity="project:other",
        generation_id="g2",
        contract_ids=["other"],
        locator={
            "locator_kind": "text", "relative_path": "Source/A.cpp", "line_start": 1, "line_end": 2,
            "content_sha256": "b" * 64,
        },
    )
    assessment = assess_evidence(normalized, [finalize(broken)], context=context())
    reasons = assessment["excluded_evidence"][0]["reason_codes"]
    assert reasons == ["SOURCE_IDENTITY_MISMATCH", "GENERATION_MISMATCH", "CONTRACT_MISMATCH", "CONTENT_DIGEST_MISMATCH"]
    assert assessment["evidence_status"] == "insufficient"


def test_required_kind_and_relationship_path_make_group_partial_not_hardcoded_satisfied() -> None:
    value = requirements()
    claims = cast(list[dict[str, object]], value["claims"])
    claim = claims[0]
    claim["required_evidence_kinds"] = ["text", "relationship_path"]
    claim["required_relationship_paths"] = [{"start_endpoint_key": "s", "end_endpoint_key": "e", "allowed_relation_types": ["calls"], "max_hops": 1}]
    normalized = normalize_evidence_requirements(value)
    canonical = normalized["claims"][0]["evidence_bindings"][0]["canonical_value_sha256"]
    assessment = assess_evidence(normalized, [finalize(text_item(canonical_value_sha256=canonical))], context=context())
    assert assessment["support_groups"][0]["satisfied"] is False
    assert assessment["evidence_status"] == "partial"
    assert assessment["reason_codes"] == ["RELATIONSHIP_PATH_INCOMPLETE", "REQUIRED_EVIDENCE_MISSING", "EVIDENCE_PARTIAL"]


def test_discovery_uses_closed_projection_without_keyerror_or_conflicts() -> None:
    requirements_value = {
        "profile": "discovery",
        "claims": [{"claim_key": "__discovery__", "required_evidence_kinds": ["text"], "evidence_bindings": [], "required_relationship_paths": []}],
    }
    normalized = normalize_evidence_requirements(requirements_value)
    first = text_item(claim_key="ignored", binding_key="ignored", canonical_value_sha256="ignored")
    second = deepcopy(first)
    second["result_id"] = "r2"
    second_locator = cast(dict[str, object], second["locator"])
    second["locator"] = {**second_locator, "line_start": 3, "line_end": 4}
    first.pop("claim_key")
    first.pop("binding_key")
    first.pop("canonical_value_sha256")
    second.pop("claim_key")
    second.pop("binding_key")
    second.pop("canonical_value_sha256")
    projection = discovery_projection(first)
    assert projection == discovery_projection({**first, "snippet": "ignored"})
    assessment = assess_evidence(normalized, [finalize(first), finalize(second)], context=context())
    assert assessment["evidence_status"] == "sufficient"
    assert assessment["conflicts"] == []


def test_reference_integrity_rejects_dangling_duplicate_and_overlap() -> None:
    from unreal_rag.evidence import validate_evidence_references

    with pytest.raises(ValueError, match="dangling"):
        validate_evidence_references(["e1"], [{"evidence_ids": ["missing"]}], [], [])
    with pytest.raises(ValueError, match="duplicate"):
        validate_evidence_references(["e1"], [{"evidence_ids": ["e1", "e1"]}], [], [])
    with pytest.raises(ValueError, match="both valid and excluded"):
        validate_evidence_references(["e1"], [{"evidence_ids": ["e1"]}], [], [{"evidence_id": "e1", "reason_codes": ["TEXT_NOT_FRESH"]}])
