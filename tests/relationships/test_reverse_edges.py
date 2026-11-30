from __future__ import annotations

from unreal_rag.contracts.relationship import (
    RelationshipContract,
    RelationshipEdge,
    RelationshipEndpoint,
)
from unreal_rag.parsers import ParsedNode, ParsedRelationship, ParseRequest, ParseResult
from unreal_rag.relationships.builder import TextRelationshipBuildInput, build_text_relationships
from unreal_rag.relationships.store import RelationshipStore


def _edges(relation: str = "calls") -> tuple[RelationshipEdge, ...]:
    result = ParseResult(
        language="cpp",
        parser="tree-sitter-cpp",
        fallback=False,
        nodes=(
            ParsedNode("function", "A", 1, 1, qualified_name="A", signature="void()"),
            ParsedNode("function", "B", 2, 2, qualified_name="B", signature="void()"),
        ),
        relationships=(ParsedRelationship(relation, "A", "B", 1),),
    )
    return build_text_relationships(
        TextRelationshipBuildInput(
            request=ParseRequest("Source/A.cpp", "void A();\nvoid B();\n"),
            result=result,
            source_identity="project-source",
            generation_id="generation-1",
            raw_engine_identity="5.8",
            parser_contract_id="p" * 64,
            relationship_contract_id=RelationshipContract.baseline().contract_id,
            content_sha256="c" * 64,
        )
    ).forward_edges


def test_store_derives_only_contract_reverse_mapping() -> None:
    store = RelationshipStore()
    store.replace_file("Source/A.cpp", _edges("calls"))
    edges = store.edges()
    assert [(edge.direction, edge.relation_type) for edge in edges] == [
        ("forward", "calls"),
        ("derived_reverse", "called_by"),
    ] or [(edge.direction, edge.relation_type) for edge in edges] == [
        ("derived_reverse", "called_by"),
        ("forward", "calls"),
    ]
    reverse = next(edge for edge in edges if edge.direction == "derived_reverse")
    forward = next(edge for edge in edges if edge.direction == "forward")
    assert reverse.derived_from_edge_id == forward.edge_id
    assert reverse.source_endpoint == forward.target_endpoint


def test_file_replace_removes_owned_forward_and_rebuilds_reverse() -> None:
    store = RelationshipStore()
    store.replace_file("Source/A.cpp", _edges("calls"))
    old_ids = {edge.edge_id for edge in store.edges()}
    store.replace_file("Source/A.cpp", _edges("inherits"))
    edges = store.edges()
    assert {edge.relation_type for edge in edges} == {"inherits"}
    assert not old_ids.intersection(edge.edge_id for edge in edges)
    store.replace_file("Source/A.cpp", ())
    assert store.edges() == ()


def test_store_rejects_mismatched_owner_and_duplicate_forward_ids() -> None:
    edge = _edges("references")[0]
    store = RelationshipStore()
    try:
        store.replace_file("Source/Other.cpp", (edge,))
    except ValueError as exc:
        assert "owner" in str(exc)
    else:
        raise AssertionError("mismatched owner must be rejected")
    try:
        store.replace_file("Source/A.cpp", (edge, edge))
    except ValueError as exc:
        assert "duplicate" in str(exc)
    else:
        raise AssertionError("duplicate edge IDs must be rejected")


def test_store_rejects_endpoint_locator_from_another_owner() -> None:
    edge = _edges("references")[0]
    forged_source = RelationshipEndpoint(
        "text_symbol",
        edge.source_endpoint.source_identity,
        {"relative_path": "Source/Injected.cpp", "line_start": 1, "line_end": 1},
        dict(edge.source_endpoint.semantic_identity),
    )
    forged = RelationshipEdge.create(
        edge.relation_type,
        forged_source,
        edge.target_endpoint,
        edge.source_location,
        generation_id=edge.generation_id,
        raw_engine_identity=edge.raw_engine_identity,
        relationship_contract_id=edge.relationship_contract_id,
        parser_contract_id=edge.parser_contract_id,
        content_sha256=edge.content_sha256,
    )
    store = RelationshipStore()
    try:
        store.replace_file("Source/A.cpp", (forged,))
    except ValueError as exc:
        assert "owner" in str(exc)
    else:
        raise AssertionError("source endpoint owner mismatch must be rejected")
