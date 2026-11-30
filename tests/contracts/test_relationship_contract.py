from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from dataclasses import replace
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.contracts.relationship import (
    RELATION_TYPES,
    RelationshipEdge,
    RelationshipEndpoint,
    RelationshipPath,
    SourceLocation,
    derive_reverse_edge,
    stable_path_sort_key,
)
from unreal_rag.relationship import validate_relationship_identity


def _text_endpoint(name: str, source_identity: str = "source-a") -> RelationshipEndpoint:
    return RelationshipEndpoint("text_symbol", source_identity, {"relative_path": "Source/A.cpp", "line_start": 1, "line_end": 2}, {"language": "cpp", "qualified_name": name, "signature": "void()"})


def _asset_endpoint(name: str) -> RelationshipEndpoint:
    return RelationshipEndpoint("asset", "source-a", {"asset_type": "blueprint", "object_path": f"/Game/{name}", "semantic_section": "dependencies"}, {"asset_identity": name})


def _text_location(source_identity: str = "source-a") -> SourceLocation:
    return SourceLocation("text", source_identity, "Source/A.cpp", 1, 2, "parser-v1", "a" * 64)


def _asset_location() -> SourceLocation:
    return SourceLocation("asset", "source-a", asset_identity="asset-A", object_path="/Game/A", semantic_section="dependencies", asset_export_contract_id="asset-export-v1", capability_id="asset.dependencies.v1", source_digest="b" * 64, snapshot_proof_sha256="c" * 64)


def _text_edge(relation: str, source: RelationshipEndpoint, target: RelationshipEndpoint, location: SourceLocation, *, generation_id: str = "g1", relationship_contract_id: str = "rc1") -> RelationshipEdge:
    return RelationshipEdge.create(relation, source, target, location, raw_engine_identity="engine:1", generation_id=generation_id, relationship_contract_id=relationship_contract_id, parser_contract_id=location.parser_contract_id, content_sha256=location.content_sha256)


def _asset_edge(source: RelationshipEndpoint, target: RelationshipEndpoint, location: SourceLocation) -> RelationshipEdge:
    return RelationshipEdge.create(
        "depends_on", source, target, location,
        raw_engine_identity="engine:1", generation_id="g1", relationship_contract_id="rc1",
        asset_export_contract_id=location.asset_export_contract_id,
        capability_id=location.capability_id, source_digest=location.source_digest,
        target_source_digest="d" * 64, target_snapshot_proof_sha256=location.snapshot_proof_sha256,
        target_asset_export_contract_id="e" * 64, target_capability_id="asset.dependencies.v1",
    )


def test_relationship_types_are_the_closed_nine_type_enum() -> None:
    assert RELATION_TYPES == frozenset({"calls", "called_by", "inherits", "overrides", "declared_in", "implemented_in", "references", "depends_on", "referenced_by"})
    with pytest.raises(ValueError, match="relation_type"):
        RelationshipEdge.create("guesses", _text_endpoint("A"), _text_endpoint("B"), _text_location(), raw_engine_identity="engine:1", generation_id="g1", relationship_contract_id="rc1")


def test_endpoint_and_location_keys_hash_the_complete_canonical_object() -> None:
    locator = {"relative_path": "Source/A.cpp", "line_start": 1, "line_end": 2}
    endpoint = RelationshipEndpoint(
        "text_symbol", "source-a", locator,
        {"language": "cpp", "qualified_name": "A", "signature": "void()"},
    )
    location = _text_location()
    assert endpoint.endpoint_key == sha256_hex(endpoint.to_mapping())
    assert location.source_location_key == sha256_hex(location.to_mapping())
    locator["relative_path"] = "../mutated.cpp"
    exported = endpoint.to_mapping()
    exported["canonical_locator"]["relative_path"] = "../also-mutated.cpp"
    assert endpoint.canonical_locator["relative_path"] == "Source/A.cpp"
    with pytest.raises(TypeError):
        endpoint.canonical_locator["relative_path"] = "../forged.cpp"  # type: ignore[index]
    assert endpoint.endpoint_key == sha256_hex(endpoint.to_mapping())
    with pytest.raises(ValueError, match="unknown|unexpected|fields"):
        RelationshipEndpoint.from_mapping({**endpoint.to_mapping(), "extra": True})


def test_reverse_edge_swaps_endpoints_and_inherits_provenance_without_recursion() -> None:
    forward = RelationshipEdge.create("calls", _text_endpoint("A"), _text_endpoint("B"), _text_location(), raw_engine_identity="engine:1", generation_id="g1", relationship_contract_id="rc1", parser_contract_id="parser-v1", content_sha256="a" * 64)
    reverse = derive_reverse_edge(forward)
    assert reverse is not None and (reverse.direction, reverse.relation_type) == ("derived_reverse", "called_by")
    assert (reverse.source_endpoint, reverse.target_endpoint) == (forward.target_endpoint, forward.source_endpoint)
    assert reverse.source_location == forward.source_location
    assert reverse.parser_contract_id == forward.parser_contract_id == "parser-v1"
    assert reverse.content_sha256 == forward.content_sha256 == "a" * 64
    assert reverse.generation_id == forward.generation_id and reverse.derived_from_edge_id == forward.edge_id
    with pytest.raises(ValueError, match="reverse|derived"):
        derive_reverse_edge(reverse)


@pytest.mark.parametrize("relation", ["calls", "references"])
def test_text_relationships_derive_reverse(relation: str) -> None:
    edge = _text_edge(relation, _text_endpoint("A"), _text_endpoint("B"), _text_location())
    assert derive_reverse_edge(edge) is not None


def test_asset_dependency_derives_referencer() -> None:
    edge = _asset_edge(_asset_endpoint("A"), _asset_endpoint("B"), _asset_location())
    reverse = derive_reverse_edge(edge)
    assert reverse is not None and reverse.relation_type == "referenced_by"


@pytest.mark.parametrize("relation", ["inherits", "overrides", "declared_in", "implemented_in"])
def test_forward_only_relationships_have_no_reverse(relation: str) -> None:
    edge = _text_edge(relation, _text_endpoint("A"), _text_endpoint("B"), _text_location())
    assert derive_reverse_edge(edge) is None


def test_path_rejects_cross_generation_source_and_cycles() -> None:
    first = _text_edge("calls", _text_endpoint("A"), _text_endpoint("B"), _text_location())
    mixed = _text_edge("references", _text_endpoint("B"), _text_endpoint("C"), _text_location(), generation_id="g2")
    with pytest.raises(ValueError, match="generation"):
        RelationshipPath.from_edges([first, mixed], relationship_contract_id="rc1")
    other = _text_edge("calls", _text_endpoint("B", "source-b"), _text_endpoint("C", "source-b"), _text_location("source-b"))
    with pytest.raises(ValueError, match="source identity"):
        RelationshipPath.from_edges([first, other], relationship_contract_id="rc1")
    back = _text_edge("calls", _text_endpoint("B"), _text_endpoint("A"), _text_location())
    with pytest.raises(ValueError, match="repeat.*endpoint"):
        RelationshipPath.from_edges([first, back], relationship_contract_id="rc1")


def test_path_sort_prioritizes_hops_then_utf8_edge_id_sequence() -> None:
    short = RelationshipPath.from_edges([_text_edge("calls", _text_endpoint("A"), _text_endpoint("B"), _text_location())], relationship_contract_id="rc1")
    longer = RelationshipPath.from_edges([_text_edge("references", _text_endpoint("A"), _text_endpoint("C"), _text_location()), _text_edge("inherits", _text_endpoint("C"), _text_endpoint("B"), _text_location())], relationship_contract_id="rc1")
    assert stable_path_sort_key(short) < stable_path_sort_key(longer)
    first = cast(RelationshipPath, SimpleNamespace(hop_count=1, edges=(SimpleNamespace(edge_id="z" * 64),)))
    second = cast(RelationshipPath, SimpleNamespace(hop_count=1, edges=(SimpleNamespace(edge_id="é" * 32),)))
    assert stable_path_sort_key(first)[1] == (("z" * 64).encode("utf-8"),)
    assert stable_path_sort_key(second)[1] == (("é" * 32).encode("utf-8"),)
    assert stable_path_sort_key(first) < stable_path_sort_key(second)


def test_edge_uses_closed_explicit_provenance_fields_and_reverse_inherits_them() -> None:
    forward = RelationshipEdge.create(
        "calls", _text_endpoint("A"), _text_endpoint("B"), _text_location(),
        raw_engine_identity="engine:1", generation_id="g1", relationship_contract_id="rc1",
        parser_contract_id="parser-v1", content_sha256="a" * 64,
    )
    reverse = derive_reverse_edge(forward)
    assert reverse is not None
    assert reverse.parser_contract_id == forward.parser_contract_id == "parser-v1"
    assert reverse.content_sha256 == forward.content_sha256 == "a" * 64
    assert reverse.asset_export_contract_id is None
    assert reverse.capability_id is None and reverse.source_digest is None

    edge = _text_edge("calls", _text_endpoint("A"), _text_endpoint("B"), _text_location())
    other = _text_edge("calls", _text_endpoint("A"), _text_endpoint("B"), _text_location(), relationship_contract_id="rc2")
    reverse = derive_reverse_edge(edge)
    assert edge.edge_id != other.edge_id and reverse is not None and reverse.edge_id != edge.edge_id


def test_direct_edge_and_path_replacement_cannot_forge_authority() -> None:
    edge = _text_edge("calls", _text_endpoint("A"), _text_endpoint("B"), _text_location())
    path = RelationshipPath.from_edges([edge], relationship_contract_id="rc1")
    with pytest.raises(ValueError, match="identity|authority"):
        replace(edge, edge_id="forged")
    with pytest.raises(ValueError, match="authority"):
        replace(edge, generation_id="g2")
    with pytest.raises(ValueError, match="authority"):
        replace(edge, raw_engine_identity="engine:2")
    with pytest.raises(ValueError, match="direction|derived"):
        replace(edge, direction="derived_reverse")
    reverse = derive_reverse_edge(edge)
    assert reverse is not None
    with pytest.raises(ValueError, match="authority"):
        replace(reverse, _forward_authority=None)
    with pytest.raises(ValueError, match="identity"):
        replace(path, path_id="forged")


def test_serialized_text_and_asset_edges_recompute_forward_and_reverse_identity() -> None:
    text_forward = _text_edge("calls", _text_endpoint("A"), _text_endpoint("B"), _text_location())
    text_path = RelationshipPath.from_edges([text_forward], relationship_contract_id="rc1")
    validate_relationship_identity(text_path.to_mapping())
    text_reverse = derive_reverse_edge(text_forward)
    assert text_reverse is not None
    text_reverse_path = RelationshipPath.from_edges([text_reverse], relationship_contract_id="rc1")
    validate_relationship_identity(
        text_reverse_path.to_mapping(), edge_authority={text_forward.edge_id: text_forward.to_mapping()}
    )

    asset_forward = _asset_edge(_asset_endpoint("A"), _asset_endpoint("B"), _asset_location())
    asset_path = RelationshipPath.from_edges([asset_forward], relationship_contract_id="rc1")
    validate_relationship_identity(asset_path.to_mapping())
    asset_reverse = derive_reverse_edge(asset_forward)
    assert asset_reverse is not None
    asset_reverse_path = RelationshipPath.from_edges([asset_reverse], relationship_contract_id="rc1")
    validate_relationship_identity(
        asset_reverse_path.to_mapping(), edge_authority={asset_forward.edge_id: asset_forward.to_mapping()}
    )


def test_wire_mapping_matches_closed_edge_and_path_schema_fields() -> None:
    edge = _text_edge("calls", _text_endpoint("A"), _text_endpoint("B"), _text_location())
    path = RelationshipPath.from_edges([edge], relationship_contract_id="rc1")
    edge_mapping = edge.to_mapping()
    assert edge_mapping["source_endpoint_key"] == edge.source_endpoint.endpoint_key
    assert edge_mapping["target_endpoint_key"] == edge.target_endpoint.endpoint_key
    assert edge_mapping["source_identity"] == "source-a"
    assert edge_mapping["raw_engine_identity"] == "engine:1"
    assert edge_mapping["relationship_contract_id"] == "rc1"
    assert path.to_mapping() == {
        "path_id": path.path_id,
        "relationship_contract_id": "rc1",
        "start_endpoint_key": edge.source_endpoint.endpoint_key,
        "end_endpoint_key": edge.target_endpoint.endpoint_key,
        "edges": [edge_mapping],
        "hop_count": 1,
        "generation_id": "g1",
        "source_identity": "source-a",
        "raw_engine_identity": "engine:1",
    }
