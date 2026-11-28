from __future__ import annotations

from unreal_rag.evidence import assess_evidence, normalize_evidence_requirements


def req() -> dict[str, object]:
    return normalize_evidence_requirements({
        "profile": "claim_support",
        "claims": [{
            "claim_key": "required",
            "required_evidence_kinds": ["text"],
            "evidence_bindings": [{
                "binding_key": "b",
                "evidence_kind": "text",
                "locator_selector": {"source_identity": "p", "generation_id": "g", "contract_ids": ["c"], "relative_path": "A", "line_start": 1, "line_end": 1},
                "canonical_value": "yes",
            }],
            "required_relationship_paths": [],
        }],
    })


def evidence(evidence_id: str, binding_key: str, freshness: str = "fresh") -> dict[str, object]:
    return {"evidence_id": evidence_id, "evidence_kind": "text", "source_identity": "p", "generation_id": "g", "contract_ids": ["c"], "freshness": freshness, "claim_key": "required", "binding_key": binding_key, "locator": {"relative_path": "A", "line_start": 1, "line_end": 1, "content_sha256": "d"}}


def test_unrelated_excluded_item_does_not_lower_sufficient_global_status() -> None:
    result = assess_evidence(req(), [evidence("good", "b"), evidence("irrelevant", "other", "stale")])
    assert result["evidence_status"] == "sufficient"
    assert result["reason_codes"] == ["EVIDENCE_SUFFICIENT"]
    assert result["excluded_evidence"][0]["reason_codes"] == ["EVIDENCE_REQUIREMENTS_INVALID", "TEXT_NOT_FRESH"]


def test_excluding_required_evidence_reports_complete_global_reasons() -> None:
    result = assess_evidence(req(), [evidence("bad", "b", "stale")])
    assert result["evidence_status"] == "insufficient"
    assert result["answerable"] is False
    assert result["reason_codes"] == ["TEXT_NOT_FRESH", "NO_VALID_EVIDENCE", "EVIDENCE_INSUFFICIENT"]
