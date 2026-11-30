from __future__ import annotations

from collections.abc import Mapping, Sequence

from .contracts.canonical import sha256_hex

REVERSE_RELATION = {"calls": "called_by", "references": "referenced_by", "depends_on": "referenced_by"}
FORWARD_ONLY_RELATIONS = {"inherits", "overrides", "declared_in", "implemented_in"}


def endpoint_key(endpoint: object) -> str:
    """Return the frozen RelationshipEndpoint RFC8785/SHA-256 identity."""
    return sha256_hex(endpoint)


def source_location_key(location: object) -> str:
    """Return the frozen SourceLocation RFC8785/SHA-256 identity."""
    return sha256_hex(location)


def edge_identity(relationship_contract_id: str, edge: Mapping[str, object]) -> str:
    """Recompute an edge identity from the frozen RelationshipContract projection."""
    source = edge.get("source_endpoint")
    target = edge.get("target_endpoint")
    location = edge.get("source_location")
    projection: dict[str, object] = {
        "relationship_contract_id": relationship_contract_id,
        "relation_type": edge.get("relation_type"),
        "direction": edge.get("direction"),
        "source_endpoint_key": endpoint_key(source),
        "target_endpoint_key": endpoint_key(target),
        "source_location_key": source_location_key(location),
        "derived_from_edge_id_or_null": edge.get("derived_from_edge_id"),
    }
    target_fields = (
        "target_source_digest", "target_snapshot_proof_sha256",
        "target_asset_export_contract_id", "target_capability_id",
    )
    target_values = tuple(edge.get(field) for field in target_fields)
    if any(value is not None for value in target_values):
        if any(not isinstance(value, str) or not value for value in target_values):
            raise ValueError("relationship edge target authority must be complete")
        projection["target_authority"] = {
            "source_digest": target_values[0],
            "snapshot_proof_sha256": target_values[1],
            "asset_export_contract_id": target_values[2],
            "capability_id": target_values[3],
        }
    return sha256_hex(projection)


def path_identity(relationship_contract_id: str, edge_ids: Sequence[str]) -> str:
    """Recompute a path identity from contract ID and ordered edge IDs."""
    return sha256_hex({"relationship_contract_id": relationship_contract_id, "edge_ids": list(edge_ids)})


def validate_relationship_identity(
    path: Mapping[str, object], *, edge_authority: Mapping[str, Mapping[str, object]] | None = None
) -> None:
    contract_id = path.get("relationship_contract_id")
    edges = path.get("edges")
    if not isinstance(contract_id, str) or not contract_id:
        raise ValueError("relationship contract identity is required")
    if not isinstance(edges, list) or not edges:
        raise ValueError("relationship path requires edges")
    if path.get("hop_count") != len(edges):
        raise ValueError("relationship path hop_count mismatch")
    edge_ids: list[str] = []
    previous_target: object | None = None
    visited_endpoint_keys: set[object] = set()
    for edge in edges:
        if not isinstance(edge, Mapping):
            raise TypeError("relationship edge must be an object")
        if edge.get("relationship_contract_id") != contract_id:
            raise ValueError("relationship edge contract identity mismatch")
        source = edge.get("source_endpoint")
        target = edge.get("target_endpoint")
        location = edge.get("source_location")
        if edge.get("source_endpoint_key") != endpoint_key(source):
            raise ValueError("relationship source endpoint key identity mismatch")
        if edge.get("target_endpoint_key") != endpoint_key(target):
            raise ValueError("relationship target endpoint key identity mismatch")
        if not isinstance(location, Mapping):
            raise TypeError("relationship edge requires source location")
        direction = edge.get("direction")
        derived_from = edge.get("derived_from_edge_id")
        relation = edge.get("relation_type")
        if direction == "forward":
            if derived_from is not None:
                raise ValueError("forward relationship edge forbids derived_from_edge_id")
            if relation not in REVERSE_RELATION and relation not in FORWARD_ONLY_RELATIONS:
                raise ValueError("invalid forward relationship relation type")
        elif direction == "derived_reverse":
            if not isinstance(derived_from, str) or not derived_from:
                raise ValueError("derived reverse relationship edge requires derived_from_edge_id")
            forward = (edge_authority or {}).get(derived_from)
            if not isinstance(forward, Mapping):
                raise ValueError("derived reverse relationship edge requires forward authority")
            if forward.get("direction") != "forward" or forward.get("derived_from_edge_id") is not None:
                raise ValueError("derived reverse relationship edge cannot be derived twice")
            if forward.get("edge_id") != derived_from or edge_identity(contract_id, forward) != derived_from:
                raise ValueError("derived reverse relationship source identity mismatch")
            if REVERSE_RELATION.get(str(forward.get("relation_type"))) != relation:
                raise ValueError("derived reverse relationship mapping mismatch")
            if source != forward.get("target_endpoint") or target != forward.get("source_endpoint"):
                raise ValueError("derived reverse relationship endpoints are not swapped")
            inherited = (
                "source_location", "source_identity", "generation_id", "raw_engine_identity",
                "parser_contract_id", "asset_export_contract_id", "capability_id", "content_sha256", "source_digest",
                "target_source_digest", "target_snapshot_proof_sha256", "target_asset_export_contract_id", "target_capability_id",
            )
            if any(edge.get(field) != forward.get(field) for field in inherited):
                raise ValueError("derived reverse relationship provenance mismatch")
        else:
            raise ValueError("invalid relationship direction")
        expected_edge_id = edge_identity(contract_id, edge)
        if edge.get("edge_id") != expected_edge_id:
            raise ValueError("relationship edge identity mismatch")
        if previous_target is not None and edge.get("source_endpoint_key") != previous_target:
            raise ValueError("relationship path edges are not continuous")
        source_endpoint_key = edge.get("source_endpoint_key")
        target_endpoint_key = edge.get("target_endpoint_key")
        if previous_target is None:
            visited_endpoint_keys.add(source_endpoint_key)
        if target_endpoint_key in visited_endpoint_keys:
            raise ValueError("relationship path repeats endpoint")
        visited_endpoint_keys.add(target_endpoint_key)
        for field in ("source_identity", "generation_id", "raw_engine_identity"):
            if path.get(field) != edge.get(field):
                raise ValueError(f"relationship path {field} mismatch")
        previous_target = edge.get("target_endpoint_key")
        edge_ids.append(expected_edge_id)
    first = edges[0]
    last = edges[-1]
    assert isinstance(first, Mapping) and isinstance(last, Mapping)
    if path.get("start_endpoint_key") != first.get("source_endpoint_key") or path.get("end_endpoint_key") != last.get(
        "target_endpoint_key"
    ):
        raise ValueError("relationship path endpoints mismatch")
    if path.get("path_id") != path_identity(contract_id, edge_ids):
        raise ValueError("relationship path identity mismatch")


def validate_relationship_locator(
    locator: Mapping[str, object],
    path: Mapping[str, object],
    *,
    edge_authority: Mapping[str, Mapping[str, object]] | None = None,
) -> None:
    validate_relationship_identity(path, edge_authority=edge_authority)
    edges = path.get("edges")
    assert isinstance(edges, list)
    edge_ids = [edge.get("edge_id") for edge in edges if isinstance(edge, Mapping)]
    expected = {
        "locator_kind": "relationship_path",
        "path_id": path.get("path_id"),
        "edge_ids": edge_ids,
        "start_endpoint_key": path.get("start_endpoint_key"),
        "end_endpoint_key": path.get("end_endpoint_key"),
    }
    if dict(locator) != expected:
        raise ValueError("relationship locator does not exactly match embedded path")
