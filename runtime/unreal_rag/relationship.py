from __future__ import annotations

from collections.abc import Mapping, Sequence

from .contracts.canonical import sha256_hex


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
    return sha256_hex({
        "relationship_contract_id": relationship_contract_id,
        "relation_type": edge.get("relation_type"),
        "direction": edge.get("direction"),
        "source_endpoint_key": endpoint_key(source),
        "target_endpoint_key": endpoint_key(target),
        "source_location_key": source_location_key(location),
        "derived_from_edge_id_or_null": edge.get("derived_from_edge_id"),
    })


def path_identity(relationship_contract_id: str, edge_ids: Sequence[str]) -> str:
    """Recompute a path identity from contract ID and ordered edge IDs."""
    return sha256_hex({"relationship_contract_id": relationship_contract_id, "edge_ids": list(edge_ids)})


def validate_relationship_identity(path: Mapping[str, object]) -> None:
    contract_id = path.get("relationship_contract_id")
    edges = path.get("edges")
    if not isinstance(contract_id, str) or not contract_id:
        raise ValueError("relationship contract identity is required")
    if not isinstance(edges, list) or not edges:
        raise ValueError("relationship path requires edges")
    edge_ids: list[str] = []
    for edge in edges:
        if not isinstance(edge, Mapping):
            raise TypeError("relationship edge must be an object")
        source = edge.get("source_endpoint")
        target = edge.get("target_endpoint")
        if edge.get("source_endpoint_key") != endpoint_key(source):
            raise ValueError("relationship source endpoint key identity mismatch")
        if edge.get("target_endpoint_key") != endpoint_key(target):
            raise ValueError("relationship target endpoint key identity mismatch")
        expected_edge_id = edge_identity(contract_id, edge)
        if edge.get("edge_id") != expected_edge_id:
            raise ValueError("relationship edge identity mismatch")
        edge_ids.append(expected_edge_id)
    if path.get("path_id") != path_identity(contract_id, edge_ids):
        raise ValueError("relationship path identity mismatch")


def validate_relationship_locator(locator: Mapping[str, object], path: Mapping[str, object]) -> None:
    validate_relationship_identity(path)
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
