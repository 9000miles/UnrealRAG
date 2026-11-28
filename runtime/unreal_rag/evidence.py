from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from .contracts.canonical import sha256_hex

REASON_ORDER = (
    "EVIDENCE_REQUIREMENTS_INVALID", "ENGINE_IDENTITY_MISMATCH", "SOURCE_IDENTITY_MISMATCH", "GENERATION_MISMATCH",
    "CONTRACT_MISMATCH", "CONTENT_DIGEST_MISMATCH", "TEXT_NOT_FRESH", "ASSET_NOT_FRESH", "ASSET_NOT_COMPLETE",
    "RELATIONSHIP_PATH_INCOMPLETE", "REQUIRED_CLAIM_MISSING", "REQUIRED_EVIDENCE_MISSING", "NO_VALID_EVIDENCE",
    "VALID_EVIDENCE_CONFLICT", "EVIDENCE_PARTIAL", "EVIDENCE_INSUFFICIENT", "EVIDENCE_SUFFICIENT",
)


def normalize_evidence_requirements(value: Mapping[str, object]) -> dict[str, Any]:
    result = deepcopy(dict(value))
    profile = result.get("profile")
    claims = result.get("claims")
    if profile not in {"claim_support", "discovery"} or not isinstance(claims, list):
        raise ValueError("invalid evidence requirements")
    if profile == "discovery":
        if len(claims) != 1 or claims[0].get("claim_key") != "__discovery__" or claims[0].get("evidence_bindings"):
            raise ValueError("discovery requires exactly __discovery__ and forbids evidence_bindings")
        return result
    if not claims:
        raise ValueError("claim_support requires claims")
    for claim in claims:
        bindings = claim.get("evidence_bindings")
        if not isinstance(bindings, list) or not bindings:
            raise ValueError("claim_support requires evidence_bindings")
        for binding in bindings:
            canonical = binding.get("canonical_value")
            if not (canonical is None or isinstance(canonical, (str, int, float, bool))) or isinstance(canonical, (list, dict)):
                raise ValueError("canonical_value must be a JSON scalar")
            binding["canonical_value_sha256"] = sha256_hex({
                "claim_key": claim["claim_key"], "binding_key": binding["binding_key"], "canonical_value": canonical,
            })
    return result


def discovery_projection(item: Mapping[str, object]) -> str:
    return sha256_hex({name: item[name] for name in ("evidence_kind", "source_identity", "generation_id", "contract_ids", "locator")})


def assess_evidence(requirements: Mapping[str, Any], items: list[dict[str, object]]) -> dict[str, Any]:
    bindings: dict[tuple[str, str], dict[str, Any]] = {}
    claims: dict[str, dict[str, Any]] = {}
    for claim in requirements["claims"]:
        claims[claim["claim_key"]] = claim
        for binding in claim["evidence_bindings"]:
            bindings[(claim["claim_key"], binding["binding_key"])] = binding

    excluded: list[dict[str, object]] = []
    grouped: dict[tuple[str, str], list[str]] = {}
    for item in items:
        reasons: list[str] = []
        key = (str(item.get("claim_key")), str(item.get("binding_key")))
        binding = bindings.get(key)
        if binding is None:
            reasons.append("EVIDENCE_REQUIREMENTS_INVALID")
        freshness = item.get("freshness")
        if item.get("evidence_kind") == "text" and freshness != "fresh":
            reasons.append("TEXT_NOT_FRESH")
        if item.get("evidence_kind") == "asset" and freshness != "fresh":
            reasons.append("ASSET_NOT_FRESH")
        if reasons:
            excluded.append({"evidence_id": item["evidence_id"], "reason_codes": _ordered(reasons)})
            continue
        assert binding is not None
        group_key = (key[0], str(binding["canonical_value_sha256"]))
        grouped.setdefault(group_key, []).append(str(item["evidence_id"]))

    support_groups = [{
        "claim_key": claim_key, "canonical_value_sha256": digest, "evidence_ids": sorted(ids, key=lambda x: x.encode("utf-8")),
        "required_evidence_kinds": claims[claim_key]["required_evidence_kinds"],
        "required_relationship_paths": claims[claim_key]["required_relationship_paths"], "satisfied": True,
    } for (claim_key, digest), ids in grouped.items()]
    by_claim: dict[str, list[dict[str, Any]]] = {}
    for group in support_groups:
        by_claim.setdefault(group["claim_key"], []).append(group)
    conflicts = [{"claim_key": key, "groups": groups, "reason_code": "VALID_EVIDENCE_CONFLICT"} for key, groups in by_claim.items() if len(groups) > 1]
    if conflicts:
        status, answerable, reasons = "conflicting", False, ["VALID_EVIDENCE_CONFLICT"]
    elif all(key in by_claim for key in claims):
        status, answerable, reasons = "sufficient", True, ["EVIDENCE_SUFFICIENT"]
    else:
        required_ids = {
            item["evidence_id"]
            for item in items
            if (str(item.get("claim_key")), str(item.get("binding_key"))) in bindings
        }
        required_reasons: list[str] = []
        for entry in excluded:
            entry_reasons = entry["reason_codes"]
            if entry["evidence_id"] in required_ids and isinstance(entry_reasons, list):
                required_reasons.extend(str(reason) for reason in entry_reasons)
        status, answerable, reasons = "insufficient", False, _ordered(required_reasons + ["NO_VALID_EVIDENCE", "EVIDENCE_INSUFFICIENT"])
    return {"evidence_status": status, "answerable": answerable, "reason_codes": reasons, "support_groups": support_groups, "conflicts": conflicts, "excluded_evidence": excluded}


def _ordered(reasons: list[str]) -> list[str]:
    present = set(reasons)
    return [reason for reason in REASON_ORDER if reason in present]
