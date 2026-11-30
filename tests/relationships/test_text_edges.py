from __future__ import annotations

from unreal_rag.contracts.relationship import RelationshipContract
from unreal_rag.parsers import ParsedNode, ParsedRelationship, ParseRequest, ParseResult
from unreal_rag.relationships.builder import TextRelationshipBuildInput, build_text_relationships


def _input(result: ParseResult) -> TextRelationshipBuildInput:
    return TextRelationshipBuildInput(
        request=ParseRequest("Source/A.cpp", "class A {};\nclass B {};\n"),
        result=result,
        source_identity="project-source",
        generation_id="generation-1",
        raw_engine_identity="5.8",
        parser_contract_id="p" * 64,
        relationship_contract_id=RelationshipContract.baseline().contract_id,
        content_sha256="c" * 64,
    )


def test_structured_success_builds_only_supported_forward_fact() -> None:
    result = ParseResult(
        language="cpp",
        parser="tree-sitter-cpp",
        fallback=False,
        nodes=(
            ParsedNode("class", "A", 1, 1, qualified_name="Game::A", signature="class"),
            ParsedNode("class", "B", 2, 2, qualified_name="Game::B", signature="class"),
        ),
        relationships=(ParsedRelationship("inherits", "Game::A", "Game::B", 1),),
    )
    built = build_text_relationships(_input(result))
    assert built.diagnostics == ()
    assert len(built.forward_edges) == 1
    edge = built.forward_edges[0]
    assert edge.relation_type == "inherits" and edge.direction == "forward"
    assert edge.source_endpoint.semantic_identity["qualified_name"] == "Game::A"
    assert edge.target_endpoint.semantic_identity["qualified_name"] == "Game::B"
    assert edge.source_location.relative_path == "Source/A.cpp"


def test_fallback_comments_and_name_cooccurrence_never_create_edges() -> None:
    result = ParseResult(
        language="cpp",
        parser="bounded-text-fallback",
        fallback=True,
        nodes=(ParsedNode("fallback_text", "Source/A.cpp", 1, 2),),
        relationships=(ParsedRelationship("calls", "A", "B", 1),),
    )
    built = build_text_relationships(_input(result))
    assert built.forward_edges == ()
    assert {item.code for item in built.diagnostics} == {"RELATIONSHIP_FALLBACK_FORBIDDEN"}


def test_ambiguous_or_missing_symbol_is_diagnostic_only() -> None:
    result = ParseResult(
        language="cpp",
        parser="tree-sitter-cpp",
        fallback=False,
        nodes=(
            ParsedNode("function", "Run", 1, 1, qualified_name="Run", signature="void()"),
            ParsedNode("function", "Run", 2, 2, qualified_name="Run", signature="int()"),
        ),
        relationships=(
            ParsedRelationship("calls", "Run", "Missing", 1),
            ParsedRelationship("calls", "Run", "Run", 1),
        ),
    )
    built = build_text_relationships(_input(result))
    assert built.forward_edges == ()
    assert [item.code for item in built.diagnostics] == [
        "RELATIONSHIP_SYMBOL_AMBIGUOUS",
        "RELATIONSHIP_SYMBOL_AMBIGUOUS",
    ]


def test_keyword_template_and_unsupported_direct_reverse_are_rejected() -> None:
    result = ParseResult(
        language="cpp",
        parser="tree-sitter-cpp",
        fallback=False,
        nodes=(
            ParsedNode("class", "A", 1, 1, qualified_name="A", signature="class"),
            ParsedNode("class", "B", 2, 2, qualified_name="B", signature="class"),
        ),
        relationships=(
            ParsedRelationship("called_by", "A", "B", 1),
            ParsedRelationship("guesses", "A", "B", 1),
        ),
    )
    built = build_text_relationships(_input(result))
    assert built.forward_edges == ()
    assert [item.code for item in built.diagnostics] == [
        "RELATIONSHIP_DIRECT_TYPE_FORBIDDEN",
        "RELATIONSHIP_DIRECT_TYPE_FORBIDDEN",
    ]


def test_out_of_range_endpoint_is_diagnostic_only() -> None:
    result = ParseResult(
        language="cpp",
        parser="tree-sitter-cpp",
        fallback=False,
        nodes=(
            ParsedNode("class", "A", 999, 1000, qualified_name="A", signature="class"),
            ParsedNode("class", "B", 2, 2, qualified_name="B", signature="class"),
        ),
        relationships=(ParsedRelationship("inherits", "A", "B", 1),),
    )
    built = build_text_relationships(_input(result))
    assert built.forward_edges == ()
    assert [item.code for item in built.diagnostics] == ["RELATIONSHIP_ENDPOINT_RANGE_INVALID"]
