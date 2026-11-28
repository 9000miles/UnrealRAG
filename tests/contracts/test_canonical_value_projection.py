from __future__ import annotations

from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.evidence import normalize_evidence_requirements


def test_scalar_canonical_values_are_projected_with_rfc8785_sha256() -> None:
    values: list[object] = ["x", 1, True, None]
    for index, value in enumerate(values):
        request = {
            "profile": "claim_support",
            "claims": [{
                "claim_key": "c",
                "required_evidence_kinds": ["text"],
                "evidence_bindings": [{
                    "binding_key": f"b{index}",
                    "evidence_kind": "text",
                    "locator_selector": {"source_identity": "p", "generation_id": "g", "contract_ids": ["c"], "relative_path": "A", "line_start": 1, "line_end": 1},
                    "canonical_value": value,
                }],
                "required_relationship_paths": [],
            }],
        }
        normalized = normalize_evidence_requirements(request)
        actual = normalized["claims"][0]["evidence_bindings"][0]["canonical_value_sha256"]
        assert actual == sha256_hex({"claim_key": "c", "binding_key": f"b{index}", "canonical_value": value})


def test_discovery_projection_ignores_summary_and_never_conflicts() -> None:
    request = {
        "profile": "discovery",
        "claims": [{
            "claim_key": "__discovery__",
            "required_evidence_kinds": ["text"],
            "evidence_bindings": [],
            "required_relationship_paths": [],
        }],
    }
    normalized = normalize_evidence_requirements(request)
    from unreal_rag.evidence import discovery_projection
    first = discovery_projection({"evidence_kind": "text", "source_identity": "p", "generation_id": "g", "contract_ids": ["c"], "locator": {"relative_path": "A", "line_start": 1, "line_end": 1}, "snippet": "one"})
    second = discovery_projection({"evidence_kind": "text", "source_identity": "p", "generation_id": "g", "contract_ids": ["c"], "locator": {"relative_path": "A", "line_start": 1, "line_end": 1}, "snippet": "two"})
    assert first == second
    assert normalized["claims"][0]["evidence_bindings"] == []
