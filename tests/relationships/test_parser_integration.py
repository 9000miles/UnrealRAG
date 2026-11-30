from __future__ import annotations

from unreal_rag.contracts.baseline import ParserContract
from unreal_rag.contracts.relationship import RelationshipContract
from unreal_rag.parsers import ParseRequest, ParserRegistry
from unreal_rag.relationships import TextRelationshipBuildInput, build_text_relationships


def test_real_cpp_parser_handles_declarations_definitions_and_overloads() -> None:
    source = (
        "class Base { public: virtual void Tick(); };\n"
        "class Hero : public Base { public: void Tick() override; void Run(); "
        "void Use(int value); void Use(float amount = 0.0f); };\n"
        "void Base::Tick() {}\n"
        "void Hero::Tick() {}\n"
        "void Hero::Run(){ Tick(); Base* p=nullptr; Use(1); }\n"
        "void Hero::Use(int v) {}\n"
        "void Hero::Use(float input) {}\n"
    )
    request = ParseRequest("Source/Hero.cpp", source)
    result = ParserRegistry.v1().parse(request)
    assert result.fallback is False
    assert {
        (node.qualified_name, node.signature)
        for node in result.nodes
        if node.qualified_name == "Hero::Use"
    } == {("Hero::Use", "Use(int)"), ("Hero::Use", "Use(float)")}
    facts = {
        (
            fact.relation_type,
            fact.source_name,
            fact.target_name,
            fact.source_signature,
            fact.target_signature,
        )
        for fact in result.relationships
    }
    assert ("overrides", "Hero::Tick", "Base::Tick", "Tick()", "Tick()") in facts
    assert ("calls", "Hero::Run", "Hero::Tick", "Run()", "Tick()") in facts
    assert ("calls", "Hero::Run", "Hero::Use", "Run()", "Use(int)") in facts
    assert ("declared_in", "Hero::Use", "Hero", "Use(float)", "class") in facts
    assert ("implemented_in", "Hero::Use", "Hero", "Use(float)", "class") in facts

    built = build_text_relationships(
        TextRelationshipBuildInput(
            request=request,
            result=result,
            source_identity="project-source",
            generation_id="generation-1",
            raw_engine_identity="5.8",
            parser_contract_id=ParserContract.v1().contract_id,
            relationship_contract_id=RelationshipContract.baseline().contract_id,
            content_sha256="c" * 64,
        )
    )
    assert built.diagnostics == ()
    use_calls = [
        edge
        for edge in built.forward_edges
        if edge.relation_type == "calls"
        and edge.target_endpoint.semantic_identity["qualified_name"] == "Hero::Use"
    ]
    assert len(use_calls) == 1
    assert use_calls[0].target_endpoint.semantic_identity["signature"] == "Use(int)"
