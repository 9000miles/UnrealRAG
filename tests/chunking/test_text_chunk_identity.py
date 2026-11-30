from __future__ import annotations

import pytest
from unreal_rag.chunking.text import TextChunk, chunk_parsed_result
from unreal_rag.contracts.baseline import ChunkerContract, ParserContract
from unreal_rag.parsers.base import ParsedNode, ParseRequest, ParseResult
from unreal_rag.parsers.registry import ParserRegistry


def parsed(text: str) -> tuple[ParseRequest, ParseResult]:
    request = ParseRequest(relative_path="Source/A.cpp", text=text)
    result = ParseResult(
        language="cpp",
        parser="tree-sitter-cpp",
        fallback=False,
        nodes=(
            ParsedNode(
                kind="function",
                name="Run",
                line_start=1,
                line_end=1,
                qualified_name="A::Run",
                signature="void Run()",
            ),
        ),
    )
    return request, result


def test_chunk_identity_is_independent_from_content_digest() -> None:
    parser_id = ParserContract.v1().contract_id
    chunker_id = ChunkerContract.v1().contract_id
    first = TextChunk.create(
        relative_path="Source/A.cpp",
        language="cpp",
        semantic_identity="function:A::Run:void Run()",
        parser_contract_id=parser_id,
        chunker_contract_id=chunker_id,
        text="void Run()",
        line_start=1,
        line_end=1,
    )
    changed = TextChunk.create(
        relative_path=first.relative_path,
        language=first.language,
        semantic_identity=first.semantic_identity,
        parser_contract_id=first.parser_contract_id,
        chunker_contract_id=first.chunker_contract_id,
        text="void Run() { Tick(); }",
        line_start=1,
        line_end=1,
    )

    assert first.chunk_identity == changed.chunk_identity
    assert first.content_sha256 != changed.content_sha256
    assert first.requires_reembedding(changed)


def test_path_or_contract_changes_logical_identity() -> None:
    base = TextChunk.create(
        relative_path="Source/A.cpp",
        language="cpp",
        semantic_identity="function:A::Run:void Run()",
        parser_contract_id=ParserContract.v1().contract_id,
        chunker_contract_id=ChunkerContract.v1().contract_id,
        text="void Run()",
        line_start=1,
        line_end=1,
    )
    renamed = TextChunk.create(
        relative_path="Source/B.cpp",
        language=base.language,
        semantic_identity=base.semantic_identity,
        parser_contract_id=base.parser_contract_id,
        chunker_contract_id=base.chunker_contract_id,
        text=base.text,
        line_start=base.line_start,
        line_end=base.line_end,
    )
    assert renamed.chunk_identity != base.chunk_identity


def test_chunker_contract_is_frozen_and_has_golden_id() -> None:
    contract = ChunkerContract.v1()
    assert contract.status == "frozen"
    assert contract.publishable is True
    assert (
        contract.contract_id == "e0a83019a395da3180b412461c2d00b90e3c0e86365a0b2688154321898ae10c"
    )
    mutated = {**contract.to_mapping(), "options": {}}
    mutated["contract_id"] = ChunkerContract.compute_id_for(mutated)
    with pytest.raises(ValueError, match="options"):
        ChunkerContract.from_mapping(mutated)


def test_duplicate_symbol_names_receive_stable_unique_occurrence_identity() -> None:
    request = ParseRequest(
        relative_path="Source/A.cpp",
        text="class A { void Run() {} };\nclass B { void Run() {} };\n",
    )
    result = ParserRegistry.v1().parse(request)
    chunks = chunk_parsed_result(
        request,
        result,
        parser_contract_id=ParserContract.v1().contract_id,
        chunker_contract=ChunkerContract.v1(),
    )
    identities = tuple(chunk.chunk_identity for chunk in chunks)
    assert len(identities) == len(set(identities))
    assert {
        chunk.semantic_identity.split(":lines=", 1)[0]
        for chunk in chunks
        if chunk.semantic_identity.startswith("function:")
    } == {"function:A::Run:Run()", "function:B::Run:Run()"}


def test_chunker_rejects_out_of_bounds_and_duplicate_nodes() -> None:
    request = ParseRequest(relative_path="Source/A.cpp", text="one line")
    out_of_bounds = ParseResult(
        language="cpp",
        parser="test",
        fallback=False,
        nodes=(ParsedNode("function", "Run", 2, 99),),
    )
    with pytest.raises(ValueError, match="line range"):
        chunk_parsed_result(
            request,
            out_of_bounds,
            parser_contract_id=ParserContract.v1().contract_id,
            chunker_contract=ChunkerContract.v1(),
        )

    duplicate = ParseResult(
        language="cpp",
        parser="test",
        fallback=False,
        nodes=(ParsedNode("function", "Run", 1, 1), ParsedNode("function", "Run", 1, 1)),
    )
    with pytest.raises(ValueError, match="duplicate parsed node"):
        chunk_parsed_result(
            request,
            duplicate,
            parser_contract_id=ParserContract.v1().contract_id,
            chunker_contract=ChunkerContract.v1(),
        )


def test_nonempty_sources_without_semantic_nodes_get_full_text_chunk() -> None:
    for relative_path, text in (
        ("Docs/A.md", "plain body\n"),
        ("Source/Globals.cpp", "int global_value;\n"),
    ):
        request = ParseRequest(relative_path=relative_path, text=text)
        result = ParserRegistry.v1().parse(request)
        assert result.nodes == ()
        chunks = chunk_parsed_result(
            request,
            result,
            parser_contract_id=ParserContract.v1().contract_id,
            chunker_contract=ChunkerContract.v1(),
        )
        assert len(chunks) == 1
        assert chunks[0].text == text.rstrip("\n")
        assert chunks[0].semantic_identity.endswith("lines=1-1:occurrence=1")


def test_whitespace_only_source_has_no_chunks_regardless_of_parser() -> None:
    request = ParseRequest(relative_path="Source/Blank.as", text="\n")
    result = ParserRegistry.v1().parse(request)
    assert (
        chunk_parsed_result(
            request,
            result,
            parser_contract_id=ParserContract.v1().contract_id,
            chunker_contract=ChunkerContract.v1(),
        )
        == ()
    )


def test_empty_source_has_no_chunks() -> None:
    request = ParseRequest(relative_path="Source/Empty.cpp", text="")
    result = ParseResult(
        language="cpp",
        parser="bounded-text-fallback",
        fallback=True,
        nodes=(ParsedNode("fallback_text", request.relative_path, 1, 1),),
    )
    assert (
        chunk_parsed_result(
            request,
            result,
            parser_contract_id=ParserContract.v1().contract_id,
            chunker_contract=ChunkerContract.v1(),
        )
        == ()
    )


def test_chunk_parsed_result_uses_semantic_node_and_line_range() -> None:
    request, result = parsed("void Run()\n")
    chunks = chunk_parsed_result(
        request,
        result,
        parser_contract_id=ParserContract.v1().contract_id,
        chunker_contract=ChunkerContract.v1(),
    )
    assert len(chunks) == 1
    assert chunks[0].semantic_identity == "function:A::Run:void Run():lines=1-1:occurrence=1"
    assert chunks[0].text == "void Run()"
    assert chunks[0].line_start == 1
    assert chunks[0].line_end == 1
