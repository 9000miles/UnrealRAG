from __future__ import annotations

import pytest
from unreal_rag.evidence import assess_evidence, normalize_evidence_requirements


def binding(value: object, key: str = "b1") -> dict[str, object]:
    return {
        "binding_key": key,
        "evidence_kind": "text",
        "locator_selector": {
            "source_identity": "project:p",
            "generation_id": "g1",
            "contract_ids": ["retrieval-v1"],
            "relative_path": "Source/A.cpp",
            "line_start": 1,
            "line_end": 2,
        },
        "canonical_value": value,
    }


def requirements(*bindings: dict[str, object]) -> dict[str, object]:
    return {
        "profile": "claim_support",
        "claims": [{
            "claim_key": "answer",
            "required_evidence_kinds": ["text"],
            "evidence_bindings": list(bindings),
            "required_relationship_paths": [],
        }],
    }


def item(evidence_id: str, binding_key: str, content: str) -> dict[str, object]:
    return {
        "evidence_id": evidence_id,
        "evidence_kind": "text",
        "source_identity": "project:p",
        "generation_id": "g1",
        "contract_ids": ["retrieval-v1"],
        "freshness": "fresh",
        "claim_key": "answer",
        "binding_key": binding_key,
        "locator": {"relative_path": "Source/A.cpp", "line_start": 1, "line_end": 2, "content_sha256": content},
    }


def test_claim_support_requires_explicit_binding() -> None:
    with pytest.raises(ValueError, match="evidence_bindings"):
        normalize_evidence_requirements(requirements())


def test_same_value_chunks_merge_and_distinct_valid_values_conflict() -> None:
    normalized = normalize_evidence_requirements(requirements(binding("x", "b1")))
    assessment = assess_evidence(normalized, [item("e1", "b1", "a"), item("e2", "b1", "b")])
    assert assessment["evidence_status"] == "sufficient"
    assert assessment["support_groups"][0]["evidence_ids"] == ["e1", "e2"]

    conflict_requirements = normalize_evidence_requirements(requirements(binding("x", "b1"), binding("y", "b2")))
    conflict = assess_evidence(conflict_requirements, [item("e1", "b1", "a"), item("e2", "b2", "b")])
    assert conflict["evidence_status"] == "conflicting"
    assert conflict["reason_codes"] == ["VALID_EVIDENCE_CONFLICT"]


def test_unbound_candidate_is_diagnostic_only() -> None:
    normalized = normalize_evidence_requirements(requirements(binding("x")))
    assessment = assess_evidence(normalized, [item("e1", "other", "a")])
    assert assessment["support_groups"] == []
    assert assessment["excluded_evidence"] == [{"evidence_id": "e1", "reason_codes": ["EVIDENCE_REQUIREMENTS_INVALID"]}]
