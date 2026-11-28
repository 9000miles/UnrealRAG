from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from typing import Any

from .contracts.canonical import sha256_hex
from .relationship import validate_relationship_identity, validate_relationship_locator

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
        if len(claims) != 1 or not isinstance(claims[0], dict):
            raise ValueError("discovery requires exactly __discovery__")
        claim = claims[0]
        if claim.get("claim_key") != "__discovery__" or claim.get("evidence_bindings"):
            raise ValueError("discovery requires exactly __discovery__ and forbids evidence_bindings")
        claim.setdefault("evidence_bindings", [])
        claim.setdefault("required_relationship_paths", [])
        return result
    if not claims:
        raise ValueError("claim_support requires claims")
    for claim in claims:
        if not isinstance(claim, dict):
            raise TypeError("claim must be an object")
        if claim.get("claim_key") == "__discovery__":
            raise ValueError("claim_support forbids the __discovery__ claim")
        required_kinds = claim.get("required_evidence_kinds")
        if not isinstance(required_kinds, list) or not required_kinds:
            raise ValueError("claim_support requires required_evidence_kinds")
        bindings = claim.get("evidence_bindings")
        if not isinstance(bindings, list) or not bindings:
            raise ValueError("claim_support requires evidence_bindings")
        for binding in bindings:
            if not isinstance(binding, dict):
                raise TypeError("binding must be an object")
            if binding.get("evidence_kind") not in required_kinds:
                raise ValueError("binding evidence_kind must be a required evidence kind")
            canonical = binding.get("canonical_value")
            if not (canonical is None or isinstance(canonical, (str, int, float, bool))) or isinstance(canonical, (list, dict)):
                raise ValueError("canonical_value must be a JSON scalar")
            binding["canonical_value_sha256"] = sha256_hex({
                "claim_key": claim["claim_key"], "binding_key": binding["binding_key"], "canonical_value": canonical,
            })
    return result


def discovery_projection(item: Mapping[str, object]) -> str:
    return sha256_hex({name: item[name] for name in ("evidence_kind", "source_identity", "generation_id", "contract_ids", "locator")})


def evidence_id(item: Mapping[str, object]) -> str:
    """Return the RFC8785/SHA-256 identity of the full closed item excluding itself."""
    return sha256_hex({key: value for key, value in item.items() if key != "evidence_id"})


def evidence_requirements_digest(requirements: Mapping[str, object], context: Mapping[str, object]) -> str:
    return sha256_hex({"requirements": requirements, "context": context})


def assess_evidence(
    requirements: Mapping[str, Any],
    items: list[dict[str, object]],
    *,
    context: Mapping[str, object] | None = None,
) -> dict[str, Any]:
    profile = str(requirements.get("profile"))
    claims: dict[str, dict[str, Any]] = {}
    bindings: dict[tuple[str, str], dict[str, Any]] = {}
    for raw_claim in requirements["claims"]:
        claim = dict(raw_claim)
        claim_key = str(claim["claim_key"])
        claims[claim_key] = claim
        for raw_binding in claim.get("evidence_bindings", []):
            binding = dict(raw_binding)
            bindings[(claim_key, str(binding["binding_key"]))] = binding

    expected_context = dict(context or {})
    excluded: list[dict[str, object]] = []
    grouped_items: dict[tuple[str, str], list[dict[str, object]]] = {}
    required_candidate_ids: set[str] = set()
    for original in items:
        item = deepcopy(original)
        item_id = str(item.get("evidence_id", ""))
        reasons: list[str] = []
        # Producers that emit full frozen EvidenceItems must use the recomputed ID.
        # Legacy/internal callers may supply opaque IDs before the closed response is built.
        if len(item_id) == 64 and item_id != evidence_id(item):
            reasons.append("CONTENT_DIGEST_MISMATCH")

        if profile == "discovery":
            claim_key = "__discovery__"
            binding_key = discovery_projection(item)
            canonical_digest = binding_key
            item["claim_key"] = claim_key
            item["binding_key"] = binding_key
            item["canonical_value_sha256"] = canonical_digest
            required_candidate_ids.add(item_id)
        else:
            claim_key = str(item.get("claim_key"))
            binding_key = str(item.get("binding_key"))
            binding_value = bindings.get((claim_key, binding_key))
            if binding_value is None:
                reasons.append("EVIDENCE_REQUIREMENTS_INVALID")
                canonical_digest = str(item.get("canonical_value_sha256", ""))
            else:
                required_candidate_ids.add(item_id)
                canonical_digest = str(binding_value["canonical_value_sha256"])
                supplied_digest = item.get("canonical_value_sha256")
                if supplied_digest not in (None, "", canonical_digest):
                    reasons.append("CONTENT_DIGEST_MISMATCH")
                selector = binding_value.get("locator_selector")
                if isinstance(selector, Mapping) and "locator_kind" in selector:
                    selector_locator = _selector_locator(selector)
                    if selector_locator and item.get("locator") != selector_locator:
                        reasons.append("CONTENT_DIGEST_MISMATCH")

        if expected_context:
            expected_engine = expected_context.get("raw_engine_identity")
            if expected_engine is not None and item.get("raw_engine_identity") != expected_engine:
                reasons.append("ENGINE_IDENTITY_MISMATCH")
            sources = expected_context.get("source_identities")
            if isinstance(sources, list) and item.get("source_identity") not in sources:
                reasons.append("SOURCE_IDENTITY_MISMATCH")
            expected_generation = _expected_generation(item, expected_context)
            if expected_generation is not None and item.get("generation_id") != expected_generation:
                reasons.append("GENERATION_MISMATCH")
            contract = expected_context.get("retrieval_contract_id")
            contract_ids = item.get("contract_ids")
            if contract is not None and (not isinstance(contract_ids, list) or contract not in contract_ids):
                reasons.append("CONTRACT_MISMATCH")

        freshness = item.get("freshness")
        kind = item.get("evidence_kind")
        if kind == "relationship_path" and profile == "claim_support":
            embedded_path = item.get("relationship_path")
            required_paths = claims.get(claim_key, {}).get("required_relationship_paths", [])
            if not isinstance(embedded_path, Mapping) or not isinstance(required_paths, list):
                reasons.append("RELATIONSHIP_PATH_INCOMPLETE")
            else:
                try:
                    locator = item.get("locator")
                    if not isinstance(locator, Mapping):
                        raise TypeError("relationship evidence requires locator")
                    edge_values = embedded_path.get("edges")
                    if not isinstance(edge_values, list):
                        raise TypeError("relationship path requires edges")
                    edge_authority = {
                        str(edge["edge_id"]): edge
                        for edge in edge_values
                        if isinstance(edge, Mapping)
                        and edge.get("direction") == "forward"
                        and isinstance(edge.get("edge_id"), str)
                    }
                    validate_relationship_locator(locator, embedded_path, edge_authority=edge_authority)
                    validate_relationship_paths(required_paths, [embedded_path], expected_context)
                except (TypeError, ValueError):
                    reasons.append("CONTENT_DIGEST_MISMATCH")
        if kind == "text" and freshness != "fresh":
            reasons.append("TEXT_NOT_FRESH")
        if kind == "asset":
            if freshness != "fresh":
                reasons.append("ASSET_NOT_FRESH")
            locator = item.get("locator")
            if isinstance(locator, Mapping) and locator.get("asset_completeness") != "complete":
                reasons.append("ASSET_NOT_COMPLETE")
        if reasons:
            excluded.append({"evidence_id": item_id, "reason_codes": _ordered(reasons)})
            continue
        grouped_items.setdefault((claim_key, canonical_digest), []).append(item)

    support_groups: list[dict[str, Any]] = []
    nonterminal: list[str] = []
    for (claim_key, digest), group_items in sorted(grouped_items.items(), key=lambda pair: (pair[0][0].encode(), pair[0][1].encode())):
        claim = claims[claim_key]
        required_kinds = list(claim.get("required_evidence_kinds", []))
        required_paths = list(claim.get("required_relationship_paths", []))
        present_kinds = {str(item.get("evidence_kind")) for item in group_items}
        missing_kinds = set(map(str, required_kinds)) - present_kinds
        paths_satisfied = _paths_satisfied(required_paths, group_items)
        satisfied = not missing_kinds and paths_satisfied
        if missing_kinds:
            nonterminal.append("REQUIRED_EVIDENCE_MISSING")
        if not paths_satisfied:
            nonterminal.append("RELATIONSHIP_PATH_INCOMPLETE")
            nonterminal.append("REQUIRED_EVIDENCE_MISSING")
        support_groups.append({
            "claim_key": claim_key,
            "canonical_value_sha256": digest,
            "evidence_ids": sorted((str(item["evidence_id"]) for item in group_items), key=lambda value: value.encode("utf-8")),
            "required_evidence_kinds": required_kinds,
            "required_relationship_paths": required_paths,
            "satisfied": satisfied,
        })

    by_claim: dict[str, list[dict[str, Any]]] = {}
    for group in support_groups:
        by_claim.setdefault(str(group["claim_key"]), []).append(group)
    conflicts = [
        {"claim_key": key, "groups": groups, "reason_code": "VALID_EVIDENCE_CONFLICT"}
        for key, groups in by_claim.items() if len(groups) > 1
    ] if profile == "claim_support" else []
    missing_claims = [key for key in claims if key not in by_claim]
    unsatisfied = [group for group in support_groups if not group["satisfied"]]
    if support_groups:
        for _ in missing_claims:
            nonterminal.extend(["REQUIRED_CLAIM_MISSING", "REQUIRED_EVIDENCE_MISSING"])

    required_exclusion_reasons: list[str] = []
    for entry in excluded:
        reason_codes = entry["reason_codes"]
        if entry["evidence_id"] in required_candidate_ids and isinstance(reason_codes, list):
            required_exclusion_reasons.extend(str(reason) for reason in reason_codes)
    nonterminal.extend(required_exclusion_reasons)

    if conflicts:
        status, answerable, reasons = "conflicting", False, _ordered(nonterminal + ["VALID_EVIDENCE_CONFLICT"])
    elif not support_groups:
        status, answerable = "insufficient", False
        reasons = _ordered(nonterminal + ["NO_VALID_EVIDENCE", "EVIDENCE_INSUFFICIENT"])
    elif missing_claims or unsatisfied:
        status, answerable = "partial", False
        reasons = _ordered(nonterminal + ["EVIDENCE_PARTIAL"])
    else:
        status, answerable, reasons = "sufficient", True, ["EVIDENCE_SUFFICIENT"]

    conflict_claims = {str(conflict["claim_key"]) for conflict in conflicts}
    partition_support = [group for group in support_groups if str(group["claim_key"]) not in conflict_claims]
    validate_evidence_references(
        [str(item.get("evidence_id", "")) for item in items], partition_support, conflicts, excluded
    )
    return {
        "evidence_status": status,
        "answerable": answerable,
        "reason_codes": reasons,
        "support_groups": support_groups,
        "conflicts": conflicts,
        "excluded_evidence": excluded,
    }


def validate_evidence_references(
    evidence_ids: list[str],
    support_groups: Sequence[Mapping[str, object]],
    conflicts: Sequence[Mapping[str, object]],
    excluded: Sequence[Mapping[str, object]],
) -> None:
    known = set(evidence_ids)
    if len(known) != len(evidence_ids):
        raise ValueError("duplicate evidence item id")
    valid: list[str] = []
    for group in _all_groups(support_groups, conflicts):
        references = group.get("evidence_ids", [])
        if not isinstance(references, list):
            raise TypeError("evidence references must be an array")
        if len(references) != len(set(map(str, references))):
            raise ValueError("duplicate evidence reference")
        valid.extend(map(str, references))
    excluded_ids = [str(entry.get("evidence_id", "")) for entry in excluded]
    if len(excluded_ids) != len(set(excluded_ids)):
        raise ValueError("duplicate excluded evidence reference")
    dangling = (set(valid) | set(excluded_ids)) - known
    if dangling:
        raise ValueError("dangling evidence reference")
    if set(valid) & set(excluded_ids):
        raise ValueError("evidence cannot be both valid and excluded")
    valid_counts: dict[str, int] = {}
    for evidence_id_value in valid:
        valid_counts[evidence_id_value] = valid_counts.get(evidence_id_value, 0) + 1
    if any(count != 1 for count in valid_counts.values()):
        raise ValueError("evidence cannot belong to multiple valid groups")
    classified = set(valid) | set(excluded_ids)
    if known - classified:
        raise ValueError("orphan evidence item")


def _all_groups(
    support_groups: Sequence[Mapping[str, object]], conflicts: Sequence[Mapping[str, object]]
) -> Iterable[Mapping[str, object]]:
    yield from support_groups
    for conflict in conflicts:
        groups = conflict.get("groups", [])
        if isinstance(groups, list):
            for group in groups:
                if isinstance(group, Mapping):
                    yield group


def _expected_generation(item: Mapping[str, object], context: Mapping[str, object]) -> object:
    source = str(item.get("source", ""))
    return context.get("engine_generation" if source in {"engine_source", "official_docs"} else "project_generation")


def _selector_locator(selector: Mapping[str, object]) -> dict[str, object]:
    context_fields = {"source_identity", "generation_id", "contract_ids"}
    return {str(key): value for key, value in selector.items() if key not in context_fields}


def validate_relationship_paths(
    required_paths: Sequence[Mapping[str, object]],
    paths: Sequence[Mapping[str, object]],
    context: Mapping[str, object],
) -> None:
    """Validate ordered path evidence against requirements and applied identity context."""
    for path in paths:
        edges_value = path.get("edges")
        if not isinstance(edges_value, list):
            raise TypeError("relationship path requires edges")
        edge_authority = {
            str(edge["edge_id"]): edge
            for edge in edges_value
            if isinstance(edge, Mapping)
            and edge.get("direction") == "forward"
            and isinstance(edge.get("edge_id"), str)
        }
        validate_relationship_identity(path, edge_authority=edge_authority)
        edges = path.get("edges")
        if not isinstance(edges, list) or not edges:
            raise ValueError("relationship path requires edges")
        if path.get("hop_count") != len(edges):
            raise ValueError("relationship path hop_count mismatch")
        if path.get("start_endpoint_key") != edges[0].get("source_endpoint_key") or path.get(
            "end_endpoint_key"
        ) != edges[-1].get("target_endpoint_key"):
            raise ValueError("relationship path endpoints mismatch")
        expected_engine = context.get("raw_engine_identity")
        expected_generation = context.get("project_generation")
        expected_sources = context.get("source_identities")
        previous_target: object | None = None
        for edge in edges:
            if not isinstance(edge, Mapping):
                raise TypeError("relationship edge must be an object")
            if previous_target is not None and edge.get("source_endpoint_key") != previous_target:
                raise ValueError("relationship path edges are not continuous")
            previous_target = edge.get("target_endpoint_key")
            if expected_engine is not None and edge.get("raw_engine_identity") != expected_engine:
                raise ValueError("relationship edge engine identity mismatch")
            if expected_generation is not None and edge.get("generation_id") != expected_generation:
                raise ValueError("relationship edge generation mismatch")
            if isinstance(expected_sources, list) and edge.get("source_identity") not in expected_sources:
                raise ValueError("relationship edge source identity mismatch")
            location = edge.get("source_location")
            if not isinstance(location, Mapping):
                raise TypeError("relationship edge requires source location")
            _validate_asset_source_location(location, context)

    for required in required_paths:
        allowed = required.get("allowed_relation_types")
        max_hops = required.get("max_hops")
        matched = False
        for path in paths:
            edges = path.get("edges")
            if not isinstance(edges, list):
                continue
            relation_types = [edge.get("relation_type") for edge in edges if isinstance(edge, Mapping)]
            matched = (
                path.get("start_endpoint_key") == required.get("start_endpoint_key")
                and path.get("end_endpoint_key") == required.get("end_endpoint_key")
                and isinstance(max_hops, int)
                and len(edges) <= max_hops
                and isinstance(allowed, list)
                and all(relation in allowed for relation in relation_types)
            )
            if matched:
                break
        if not matched:
            raise ValueError("required relationship path is not satisfied")


def _validate_asset_source_location(location: Mapping[str, object], context: Mapping[str, object]) -> None:
    if location.get("location_kind") != "asset":
        return
    manifest = context.get("asset_manifest")
    asset_identity = location.get("asset_identity")
    if not isinstance(manifest, Mapping) or asset_identity not in manifest:
        raise ValueError("asset source location is absent from applied manifest")
    expected = manifest[asset_identity]
    if not isinstance(expected, Mapping):
        raise TypeError("asset manifest entry must be an object")
    for field in ("asset_export_contract_id", "source_digest", "snapshot_proof_sha256"):
        if location.get(field) != expected.get(field):
            raise ValueError(f"asset source location {field} mismatch")


def _paths_satisfied(paths: list[object], items: list[dict[str, object]]) -> bool:
    if not paths:
        return True
    relationship_items = [item for item in items if item.get("evidence_kind") == "relationship_path"]
    for required in paths:
        if not isinstance(required, Mapping):
            return False
        matched = False
        for item in relationship_items:
            locator = item.get("locator")
            embedded_path = item.get("relationship_path")
            if not isinstance(locator, Mapping):
                continue
            candidate = embedded_path if isinstance(embedded_path, Mapping) else locator
            if all(candidate.get(key) == required.get(key) for key in ("start_endpoint_key", "end_endpoint_key")):
                matched = True
                break
        if not matched:
            return False
    return True


def _ordered(reasons: list[str]) -> list[str]:
    present = set(reasons)
    return [reason for reason in REASON_ORDER if reason in present]
